"""
Shared plumbing of the ingress queue service.

Per-row claims, the processing-history log, and the path helpers every part of the
queue uses (video file test, ingest root, source folder of a file).
"""

import os
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from config.settings import settings
from db.models import IngressProcessingHistory as DBIngressProcessingHistory
from services import storage_paths
from services.ingress_queue.models import (
    QUEUE_PROCESSING,
    IngressQueueItem,
    queue_item_busy,
)
from utils.logging import logger


class QueueBase:
    """Claims, history and path helpers shared by every part of the queue service."""

    def claim_locked(self, item: IngressQueueItem) -> None:
        """Take the per-row claim on ``item`` (caller holds ``self.lock``).

        Raises QueueItemBusy when another action holds it, or its status is ``processing``
        (an undo or an accept in progress marks it so, and rows restored mid-run say so too).
        Every claim is released with ``release_claim`` in a ``finally``.
        """
        if item.status == QUEUE_PROCESSING or item.id in self._claimed_ids:
            raise queue_item_busy(item.id)
        self._claimed_ids.add(item.id)

    def release_claim(self, item: IngressQueueItem) -> None:
        with self.lock:
            self._claimed_ids.discard(item.id)

    def is_claimed(self, item_id: str) -> bool:
        with self.lock:
            return item_id in self._claimed_ids

    @staticmethod
    def _to_datetime(value: Optional[float]) -> Optional[datetime]:
        if value is None:
            return None
        if isinstance(value, datetime):
            return value
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (TypeError, ValueError, OSError):
            return None

    def _build_history_item(
        self,
        item: IngressQueueItem,
        event: str,
        extra: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        history_item: Dict[str, Any] = {
            "event": event,
            "item_id": item.id,
            "file_path": item.file_path,
            "file_name": item.file_name,
            "ingress_path": item.ingress_path,
            "status": item.status,
            "priority": item.priority,
            "attempts": item.attempts,
            "last_error": item.last_error,
            "confidence_score": item.confidence_score,
            "assignment_id": item.assignment_id,
            "parsed_info": dict(item.parsed_info or {}),
            "best_match": dict(item.best_match or {}),
            "match_candidates": list(item.match_candidates or []),
            "media_duration_ms": item.media_duration_ms,
            "proposed_path": item.proposed_path,
            "is_alternate_version": bool(item.is_alternate_version),
            "version_number": item.version_number,
            "special_feature_number": item.special_feature_number,
            "unknown_episode_label": item.unknown_episode_label,
            "classification_override": item.classification_override,
            "queued_at": item.queued_at,
            "processed_at": item.processed_at,
            "recorded_at": time.time(),
        }
        resolved_match = self._proposal_matches.get(item.id)
        if resolved_match:
            history_item["resolved_match"] = dict(resolved_match)
        if extra:
            history_item.update(extra)
        return history_item

    async def _record_history_event(
        self,
        item: IngressQueueItem,
        event: str,
        extra: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        history_item = self._build_history_item(item, event, extra)

        with self.lock:
            self.processing_history.append(history_item)

        await self._persist_processing_history(history_item)
        logger.info(
            "Ingress history event recorded",
            item_id=item.id,
            history_event=event,
            status=item.status,
            assignment_id=item.assignment_id,
        )
        return history_item

    @staticmethod
    def _is_video_file_path(file_path: str) -> bool:
        ext = os.path.splitext(file_path)[1].lower()
        return ext in {value.lower() for value in settings.supported_video_extensions}

    @staticmethod
    def _infer_ingress_root(file_path: str, explicit_ingress_path: Optional[str] = None) -> str:
        if explicit_ingress_path:
            return os.path.abspath(explicit_ingress_path)

        normalized_path = os.path.abspath(file_path)
        candidates = [os.path.abspath(path) for path in storage_paths.ingest_roots() if path]
        matches = [path for path in candidates if QueueBase._is_within_path(normalized_path, path)]
        if matches:
            return max(matches, key=len)

        return os.path.dirname(normalized_path)

    def get_item(self, item_id: str) -> Optional[Dict[str, Any]]:
        with self.lock:
            item = self.items_by_id.get(item_id)
            return self._item_view(item) if item else None

    # ------------------------------------------------------------------
    # Stored proposals
    # ------------------------------------------------------------------
    #
    # A proposal is the proposed path plus the role it implies (main feature,
    # Version N, Special Feature N, Unknown Episode N). It depends on the other
    # queue items matched to the same title or sitting in the same source
    # folder, and on what already exists in the destination folder. It is
    # recomputed when one of those queue items changes, then stored on the item
    # and its database row, so reading the queue never touches the filesystem.
    # Changes made on the NAS outside the queue are picked up by the next
    # refresh, and always right before a file is organized.

    @staticmethod
    def _source_root_for(file_path: Optional[str], ingress_path: Optional[str]) -> str:
        """Top-level folder under the ingress root that a file arrived in."""
        if not file_path:
            return os.path.abspath(ingress_path or ".")

        file_path_abs = os.path.abspath(file_path)
        ingress_root_abs = os.path.abspath(ingress_path or os.path.dirname(file_path_abs))
        if QueueBase._is_within_path(file_path_abs, ingress_root_abs):
            rel = os.path.relpath(file_path_abs, ingress_root_abs)
            top_segment = rel.split(os.sep, 1)[0]
            if top_segment and top_segment not in (".", ".."):
                return os.path.join(ingress_root_abs, top_segment)
        return os.path.dirname(file_path_abs)

    def _item_view(self, item: IngressQueueItem) -> Dict[str, Any]:
        """Item as the API returns it: the stored proposal together with the
        match it was resolved with."""
        view = item.to_dict()
        resolved_match = self._proposal_matches.get(item.id)
        if resolved_match:
            view["best_match"] = dict(resolved_match)
        return view

    async def _persist_processing_history(self, history_item: Dict[str, Any]) -> None:
        if self.db_session_factory is not None:
            try:
                async with self.db_session_factory() as session:
                    session.add(
                        DBIngressProcessingHistory(
                            queue_item_id=history_item.get("item_id"),
                            snapshot=dict(history_item),
                        )
                    )
                    await session.commit()
            except Exception as exc:
                logger.warning("Failed to persist processing history to database", error=str(exc))

    @staticmethod
    def _is_within_path(path: str, parent: str) -> bool:
        """Return True when path is the same as or nested under parent."""
        try:
            return os.path.commonpath([os.path.abspath(path), os.path.abspath(parent)]) == os.path.abspath(parent)
        except ValueError:
            return False

    def _resolve_source_root(self, item: IngressQueueItem) -> str:
        """Resolve the top-level source folder under ingress root for a queue item."""
        return self._source_root_for(item.file_path, item.ingress_path)
