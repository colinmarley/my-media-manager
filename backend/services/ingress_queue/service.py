"""
Ingress queue service for automated media pipeline.

Maintains in-memory queue state for detected ingress files and exposes
operations for processing, retrying, and tracking status transitions.

The methods live in mixins, one module per part of the queue (see
``services/ingress_queue/__init__.py``); this class holds the state they share.
"""

import threading
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy import select

from db.models import IngressProcessingHistory as DBIngressProcessingHistory
from services.disc_track_mapper import SetMapping
from services.filename_parser import FilenameParser
from services.content_verifier import ContentVerifier
from services.ingest_ai_classifier import IngestAIClassifier
from services.ingress_queue.models import (
    QUEUE_AUTO_ASSIGNED,
    QUEUE_COMPLETED,
    QUEUE_DISMISSED,
    QUEUE_FAILED,
    QUEUE_IGNORED,
    QUEUE_NEEDS_REVIEW,
    QUEUE_PENDING,
    QUEUE_PROCESSING,
    IngressQueueItem,
)
from services.ingress_queue.base import QueueBase
from services.ingress_queue.intake import IntakeMixin
from services.ingress_queue.matching import MatchingMixin
from services.ingress_queue.classification import ClassificationMixin
from services.ingress_queue.manual_actions import ManualActionsMixin
from services.ingress_queue.proposals import ProposalsMixin
from services.ingress_queue.proposal_paths import ProposalPathsMixin
from services.ingress_queue.restore import RestoreMixin
from services.ingress_queue.cleanup import CleanupMixin
from services.ingress_queue.persistence import PersistenceMixin
from utils.logging import logger


class IngressQueueService(
    IntakeMixin,
    MatchingMixin,
    ClassificationMixin,
    ManualActionsMixin,
    ProposalsMixin,
    ProposalPathsMixin,
    RestoreMixin,
    CleanupMixin,
    PersistenceMixin,
    QueueBase,
):
    """In-memory queue and processing coordinator for ingress files."""

    def __init__(
        self,
        parser: Optional[FilenameParser] = None,
        auto_matcher_service: Optional[Any] = None,
        assignment_orchestrator: Optional[Any] = None,
        auto_assign_threshold: int = 80,
        db_session_factory: Optional[Any] = None,
        ai_classifier: Optional[IngestAIClassifier] = None,
        content_verifier: Optional[ContentVerifier] = None,
    ):
        self.parser = parser or FilenameParser()
        self.auto_matcher_service = auto_matcher_service
        self.assignment_orchestrator = assignment_orchestrator
        self.auto_assign_threshold = max(0, min(auto_assign_threshold, 100))
        self.db_session_factory = db_session_factory
        self.ai_classifier = ai_classifier
        self.content_verifier = content_verifier
        self.lock = threading.RLock()

        self.items_by_id: Dict[str, IngressQueueItem] = {}
        self.item_order: List[str] = []
        self.path_to_item_id: Dict[str, str] = {}
        # file_path -> (row id, status) for every persisted row, loaded at startup and kept current by
        # _persist_queue_item, so a re-detected file after a restart updates its row (and an ignored file
        # stays ignored) instead of getting a fresh pending row.
        self.persisted_paths: Dict[str, Tuple[str, str]] = {}
        # Paths a rip has announced it is about to deliver to (api/rips.py). A file arriving at one is
        # a new file even when the path's old row was closed as ignored: the file that row was about
        # has since been organized away, and the ripper never overwrites an existing file.
        self.rip_expected_paths: Set[str] = set()
        # Manifest files already read while looking for a rip record that never arrived by API.
        self._rip_manifests_seen: Set[str] = set()
        self.processing_history: List[Dict[str, Any]] = []

        # Match each stored proposal was resolved with, when it differs from the
        # matcher's own result (a companion file inheriting its folder's match,
        # an episode completed from the filename). Rebuilt by every refresh.
        self._proposal_matches: Dict[str, Dict[str, Any]] = {}
        # Items whose destination is being resolved and organized right now; a
        # proposal refresh running in a worker thread must not touch them.
        self._organizing_ids: Set[str] = set()
        # Per-row claims: the id of every item an action is working on right now (the auto-processor
        # matching it, a person's accept / assign / ignore / undo...). One holder at a time; anyone
        # else gets QueueItemBusy (409) instead of running concurrently. In process and under
        # self.lock: there is one backend process and the in-memory item is what every path writes.
        self._claimed_ids: Set[str] = set()
        # Items whose row write failed after every retry; flush_unsaved_items tries them again.
        self._unsaved_item_ids: Set[str] = set()
        # One proposal refresh at a time, so an older snapshot can never be
        # written over a newer one.
        self._proposal_refresh_lock = threading.Lock()
        # Track-set mappings by (folder, tracks and durations), so every file of
        # a disc rip reuses the mapping computed for its first file.
        self._track_set_cache: Dict[Tuple[str, Tuple[Tuple[str, Any], ...]], Optional[SetMapping]] = {}

    def get_queue_items(self, status: Optional[str] = None) -> List[Dict[str, Any]]:
        """Queue items with their stored proposals. No filesystem access."""
        with self.lock:
            items = [self.items_by_id[item_id] for item_id in self.item_order]
            if status is not None:
                items = [item for item in items if item.status == status]
            return [self._item_view(item) for item in items]

    def get_queue_status(self) -> Dict[str, Any]:
        with self.lock:
            counts = {
                QUEUE_PENDING: 0,
                QUEUE_PROCESSING: 0,
                QUEUE_AUTO_ASSIGNED: 0,
                QUEUE_NEEDS_REVIEW: 0,
                QUEUE_FAILED: 0,
                QUEUE_COMPLETED: 0,
                QUEUE_IGNORED: 0,
                QUEUE_DISMISSED: 0,
            }

            for item_id in self.item_order:
                item = self.items_by_id[item_id]
                counts[item.status] = counts.get(item.status, 0) + 1

            return {
                "total": len(self.item_order),
                "counts": counts,
                # Items whose latest state could not be written to the database (retried in the background).
                "unsaved": len(self._unsaved_item_ids),
                "recent": [
                    history_item
                    for history_item in self.processing_history[-25:]
                ],
            }

    def get_processing_history(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self.lock:
            if limit <= 0:
                return []
            return list(self.processing_history[-limit:])

    async def get_processing_history_persisted(self, limit: int = 100) -> List[Dict[str, Any]]:
        if limit <= 0:
            return []

        if self.db_session_factory is None:
            return self.get_processing_history(limit=limit)

        try:
            async with self.db_session_factory() as session:
                result = await session.execute(
                    select(DBIngressProcessingHistory)
                    .order_by(DBIngressProcessingHistory.created_at.desc())
                    .limit(limit)
                )
                rows = list(result.scalars().all())

            if not rows:
                return self.get_processing_history(limit=limit)

            items: List[Dict[str, Any]] = []
            for row in reversed(rows):
                snapshot = dict(row.snapshot or {})
                snapshot.setdefault("db_id", row.id)
                if row.created_at is not None:
                    snapshot.setdefault("created_at", row.created_at.isoformat())
                items.append(snapshot)
            return items
        except Exception as exc:
            logger.warning("Failed to load persisted ingress history", error=str(exc))
            return self.get_processing_history(limit=limit)

    def clear(self) -> int:
        with self.lock:
            count = len(self.item_order)
            self.items_by_id.clear()
            self.item_order.clear()
            self.path_to_item_id.clear()
            self.processing_history.clear()
            self._proposal_matches.clear()
            return count
