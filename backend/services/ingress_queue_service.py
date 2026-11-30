"""
Ingress queue service for automated media pipeline.

Maintains in-memory queue state for detected ingress files and exposes
operations for processing, retrying, and tracking status transitions.
"""

import asyncio
import glob
import os
import re
import shutil
import threading
import time
import uuid
from collections import defaultdict
from dataclasses import asdict, dataclass, fields as dataclass_fields
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from config.settings import settings
from db.models import IngressProcessingHistory as DBIngressProcessingHistory
from db.models import IngressQueueItem as DBIngressQueueItem
from services.auto_matcher_service import AutoMatcherService
from services.disc_track_mapper import (
    ROLE_EPISODE,
    DiscTrackMapper,
    SetMapping,
    TrackFile,
    is_track_stem,
)
from services.filename_parser import FilenameParser
from services import storage_paths
from services.content_verifier import ContentVerifier, claim_of, is_current
from services.ingest_ai_classifier import IngestAIClassifier
from services.path_builder import ROLE_MAIN, ROLE_SPECIAL, ROLE_VERSION, PathBuilder
from utils.logging import logger

try:
    from pymediainfo import MediaInfo as _MediaInfo
    _MEDIAINFO_AVAILABLE = True
except ImportError:
    _MEDIAINFO_AVAILABLE = False


def _get_file_duration(file_path: str) -> Optional[float]:
    """Return duration in milliseconds for a media file, or None on failure."""
    if not _MEDIAINFO_AVAILABLE or not os.path.isfile(file_path):
        return None
    try:
        info = _MediaInfo.parse(file_path)
        for track in info.tracks:
            if track.track_type == "General" and track.duration is not None:
                return float(track.duration)
    except Exception:
        logger.warning("MediaInfo duration lookup failed", file_path=file_path, exc_info=True)
    return None


QUEUE_PENDING = "pending"
QUEUE_PROCESSING = "processing"
QUEUE_AUTO_ASSIGNED = "auto_assigned"
QUEUE_NEEDS_REVIEW = "needs_review"
QUEUE_FAILED = "failed"
QUEUE_COMPLETED = "completed"
QUEUE_IGNORED = "ignored"
# A person said "not now" to this file. Unlike `failed` nothing went wrong, and
# unlike `ignored` it is not final: Retry puts it back in the queue.
QUEUE_DISMISSED = "dismissed"
# Path-index marker only, never a row status: the row was closed because its file left
# the ingest folder. Nobody chose to ignore that file, so if one turns up at the path
# again it is queued as new (an `ignored` path stays ignored).
PATH_INDEX_GONE = "gone"
QUEUE_ACTIVE_STATUSES = {QUEUE_PENDING, QUEUE_PROCESSING, QUEUE_AUTO_ASSIGNED}
QUEUE_TERMINAL_STATUSES = {QUEUE_COMPLETED, QUEUE_IGNORED}
QUEUE_ALL_STATUSES = (
    QUEUE_PENDING,
    QUEUE_PROCESSING,
    QUEUE_AUTO_ASSIGNED,
    QUEUE_NEEDS_REVIEW,
    QUEUE_FAILED,
    QUEUE_COMPLETED,
    QUEUE_IGNORED,
    QUEUE_DISMISSED,
)
VALID_CLASSIFICATION_OVERRIDES = {"main_feature", "special_feature", "alternate_version"}
# parsed_info key that holds a file for review whatever the matcher finds. Set
# by hold_files_for_review (e.g. a folder removed from the library, which still
# carries its [imdbid-...] tag and would otherwise be auto-assigned straight
# back); kept across reprocessing like classification_override; cleared by a
# manual assignment.
HOLD_REASON_KEY = "hold_reason"


class QueueItemBusy(ValueError):
    """Another action holds this item (the auto-processor or a person's accept, assign, undo...).

    Acting on it now would run concurrently with that action: the file could be filed twice or the
    decision lost. The routes answer 409; the caller tries again in a moment.
    """


def queue_item_busy(item_id: str) -> QueueItemBusy:
    return QueueItemBusy(f"Queue item '{item_id}' is being processed; try again in a moment")


def _to_epoch_seconds(value: Any) -> Optional[float]:
    """Normalize persisted timestamp values (datetime/epoch/ISO) to epoch seconds."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, datetime):
        return value.timestamp()
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except ValueError:
        return None


def queue_item_from_row(row: Any) -> Optional[Dict[str, Any]]:
    """Convert a persisted ingress_queue row (ORM row or mapping) into queue-item fields.

    Lets queue state be rebuilt from Postgres so items detected before a restart stay triageable.
    """
    if isinstance(row, IngressQueueItem):
        return row.to_dict()

    read = row.get if isinstance(row, dict) else (lambda key, default=None: getattr(row, key, default))
    item_id = read("id")
    file_path = read("file_path")
    if not item_id or not file_path:
        return None

    parsed_info = dict(read("parsed_info") or {})
    return {
        "id": str(item_id),
        "file_path": str(file_path),
        "file_name": str(read("file_name") or os.path.basename(str(file_path))),
        "ingress_path": str(read("ingress_path") or ""),
        "file_size": int(read("file_size") or 0),
        "detected_at": _to_epoch_seconds(read("detected_at")) or 0.0,
        "queued_at": _to_epoch_seconds(read("queued_at")) or 0.0,
        "status": str(read("status") or QUEUE_PENDING),
        "priority": int(read("priority") or 5),
        "attempts": int(read("attempts") or 0),
        "last_attempt": _to_epoch_seconds(read("last_attempt")),
        "processed_at": _to_epoch_seconds(read("processed_at")),
        "last_error": read("last_error"),
        "confidence_score": read("confidence_score"),
        "assignment_id": read("assignment_id"),
        "parsed_info": parsed_info,
        "best_match": dict(read("best_match") or {}),
        "match_candidates": list(read("match_candidates") or []),
        "media_duration_ms": read("media_duration_ms"),
        "proposed_path": read("proposed_path"),
        "classification_override": parsed_info.get("classification_override"),
    }


@dataclass
class IngressQueueItem:
    id: str
    file_path: str
    file_name: str
    ingress_path: str
    file_size: int
    detected_at: float
    queued_at: float
    status: str
    priority: int
    attempts: int = 0
    last_attempt: Optional[float] = None
    processed_at: Optional[float] = None
    last_error: Optional[str] = None
    confidence_score: Optional[int] = None
    assignment_id: Optional[str] = None
    parsed_info: Optional[Dict[str, Any]] = None
    best_match: Optional[Dict[str, Any]] = None
    match_candidates: Optional[List[Dict[str, Any]]] = None
    media_duration_ms: Optional[float] = None
    proposed_path: Optional[str] = None
    is_alternate_version: bool = False
    version_number: Optional[int] = None
    special_feature_number: Optional[int] = None
    unknown_episode_label: Optional[str] = None
    classification_override: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


QUEUE_ITEM_FIELDS = {field.name for field in dataclass_fields(IngressQueueItem)}


class IngressQueueService:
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
        matches = [path for path in candidates if IngressQueueService._is_within_path(normalized_path, path)]
        if matches:
            return max(matches, key=len)

        return os.path.dirname(normalized_path)

    def add_from_watcher(
        self,
        queued_file: Any,
        priority: int = 5,
    ) -> Optional[IngressQueueItem]:
        """Add a queued watcher file to the ingress queue."""
        if not self._is_video_file_path(queued_file.file_path):
            logger.info(
                "Skipping non-video ingress file",
                file_path=queued_file.file_path,
            )
            return None

        with self.lock:
            self._forget_filed_item(queued_file.file_path)
            existing_id = self.path_to_item_id.get(queued_file.file_path)
            if existing_id is not None:
                existing_item = self.items_by_id[existing_id]
                closed_as_gone = existing_item.last_error == self.MISSING_CLEARED_NOTE
                if (
                    existing_item.status == QUEUE_IGNORED
                    and not closed_as_gone
                    and queued_file.file_path not in self.rip_expected_paths
                ):
                    # A reviewer decided to ignore this file; seeing it again doesn't undo that.
                    # (A row closed because its file had left the folder is different: nobody
                    # ignored that file, so it is queued again below.)
                    logger.info("Ignored ingress file re-detected; leaving it ignored", item_id=existing_id,
                                file_path=queued_file.file_path)
                    return existing_item
                if existing_item.status not in {QUEUE_PENDING, QUEUE_PROCESSING}:
                    existing_item.status = QUEUE_PENDING
                    existing_item.last_error = None
                    existing_item.processed_at = None
                    existing_item.queued_at = time.time()
                    existing_item.priority = max(1, min(priority, 10))
                self.rip_expected_paths.discard(queued_file.file_path)
                return existing_item

            persisted = self.persisted_paths.get(queued_file.file_path)
            expected_rip = queued_file.file_path in self.rip_expected_paths
            self.rip_expected_paths.discard(queued_file.file_path)
            if persisted is not None and persisted[1] == QUEUE_IGNORED and not expected_rip:
                # Not in memory (e.g. after a restart) but ignored in Postgres: don't resurrect it.
                logger.info("Ignored ingress file re-detected after restart; skipping", item_id=persisted[0],
                            file_path=queued_file.file_path)
                return None

            # Re-use the persisted row's id so the re-detected file updates that row, not a duplicate.
            item_id = persisted[0] if persisted is not None else str(uuid.uuid4())
            queue_item = IngressQueueItem(
                id=item_id,
                file_path=queued_file.file_path,
                file_name=queued_file.file_name,
                ingress_path=queued_file.ingress_path,
                file_size=queued_file.file_size,
                detected_at=queued_file.detected_at,
                queued_at=queued_file.queued_at,
                status=QUEUE_PENDING,
                priority=max(1, min(priority, 10)),
                media_duration_ms=None,
            )

            self.items_by_id[item_id] = queue_item
            self.path_to_item_id[queued_file.file_path] = item_id
            self.item_order.append(item_id)

        logger.info(
            "Ingress queue item added",
            item_id=queue_item.id,
            file_path=queue_item.file_path,
            priority=queue_item.priority,
        )
        return queue_item

    async def _rip_declaration_for(self, candidate: IngressQueueItem, source_root: str) -> Optional[Dict[str, Any]]:
        """What a rip declared this file to be, or None.

        The record normally arrives by API before the file does. When it did not (the library was
        down while the ripper delivered), the manifest the ripper left in the folder is read instead.
        A lookup that fails is logged and treated as "no record": matching falls back to the name.
        """
        if self.db_session_factory is None:
            return None
        from services import rip_records
        try:
            async with self.db_session_factory() as session:
                declaration = await rip_records.declaration_for_path(session, candidate.file_path, candidate.file_size)
                if declaration is not None:
                    return declaration
                # Ingest folders are named "Title (Year) [imdbid-tt...]": the brackets must not be
                # read as a glob character class.
                found = await asyncio.to_thread(
                    glob.glob, os.path.join(glob.escape(source_root), rip_records.MANIFEST_GLOB)
                )
                manifests = [path for path in found if path not in self._rip_manifests_seen]
                if not manifests:
                    return None
                self._rip_manifests_seen.update(manifests)
                imported = await rip_records.import_manifest_files(session, manifests)
                await session.commit()
                logger.info("Rip manifest read from the ingest folder", folder=source_root, rips=imported)
                return await rip_records.declaration_for_path(session, candidate.file_path, candidate.file_size)
        except Exception as exc:  # pylint: disable=broad-except
            logger.warning("Rip record lookup failed", file_path=candidate.file_path, error=str(exc))
            return None

    def expect_rip_paths(self, paths: Iterable[str]) -> None:
        """Announce paths a rip is about to deliver to (see ``rip_expected_paths``)."""
        # The watcher reports paths in the OS's own form; a rip record carries them with forward slashes.
        with self.lock:
            self.rip_expected_paths.update(os.path.normpath(str(path)) for path in paths if path)

    def requeue_ripped_file(self, file_path: str) -> Optional[IngressQueueItem]:
        """Queue a file a rip has just delivered, if the queue would otherwise skip it.

        Only acts when the path is untracked or its row is ignored or completed: an item that is
        pending, under review or already assigned is left exactly as it is.

        A completed row means the file that was at this path has been filed and moved away, so a
        file there now is a different one (a later disc's first extra gets the same ingest name as
        an earlier disc's). It starts again as a new item under the row's id: nothing the earlier
        file was matched or confirmed as carries over.
        """
        file_path = os.path.normpath(file_path)
        with self.lock:
            self.rip_expected_paths.discard(file_path)
            existing_id = self.path_to_item_id.get(file_path)
            if existing_id is not None:
                status: Optional[str] = self.items_by_id[existing_id].status
            else:
                persisted = self.persisted_paths.get(file_path)
                status = persisted[1] if persisted is not None else None
        if status is not None and status not in {QUEUE_IGNORED, QUEUE_COMPLETED}:
            return None
        return self.add_manual_file(file_path)

    def _forget_filed_item(self, file_path: str) -> None:
        """Drop the in-memory item of a file that was filed from ``file_path`` (lock held).

        A completed item's file has been moved into the library, so a file at that path now is
        a different one. The next add builds a clean item under the same row id (file_path is
        unique): the earlier file's match, type and reviewer confirmation must not carry over.
        """
        existing_id = self.path_to_item_id.get(file_path)
        if existing_id is None or self.items_by_id[existing_id].status != QUEUE_COMPLETED:
            return
        self.items_by_id.pop(existing_id, None)
        self.path_to_item_id.pop(file_path, None)
        self.item_order = [i for i in self.item_order if i != existing_id]
        self._proposal_matches.pop(existing_id, None)
        self.persisted_paths.setdefault(file_path, (existing_id, QUEUE_COMPLETED))

    def add_manual_file(
        self,
        file_path: str,
        priority: int = 5,
        ingress_path: Optional[str] = None,
    ) -> Optional[IngressQueueItem]:
        """Manually add an existing file to the ingress queue.

        Returns the existing item if the file path is already tracked.
        """
        if not self._is_video_file_path(file_path):
            logger.info("Skipping manual add for non-video file", file_path=file_path)
            return None

        resolved_ingress_path = self._infer_ingress_root(file_path, ingress_path)

        with self.lock:
            self._forget_filed_item(file_path)
            existing_id = self.path_to_item_id.get(file_path)
            if existing_id is not None:
                existing_item = self.items_by_id[existing_id]
                if existing_item.status not in {QUEUE_PENDING, QUEUE_PROCESSING}:
                    existing_item.status = QUEUE_PENDING
                    existing_item.last_error = None
                    existing_item.processed_at = None
                    existing_item.queued_at = time.time()
                    existing_item.priority = max(1, min(priority, 10))
                return existing_item

            now = time.time()
            # An explicit manual add may re-queue an ignored file, but it updates the persisted row.
            persisted = self.persisted_paths.get(file_path)
            item_id = persisted[0] if persisted is not None else str(uuid.uuid4())
            file_name = os.path.basename(file_path)
            file_size = os.path.getsize(file_path) if os.path.isfile(file_path) else 0
            queue_item = IngressQueueItem(
                id=item_id,
                file_path=file_path,
                file_name=file_name,
                ingress_path=resolved_ingress_path,
                file_size=file_size,
                detected_at=now,
                queued_at=now,
                status=QUEUE_PENDING,
                priority=max(1, min(priority, 10)),
                media_duration_ms=None,
            )

            self.items_by_id[item_id] = queue_item
            self.path_to_item_id[file_path] = item_id
            self.item_order.append(item_id)

        logger.info(
            "Manual ingress queue item added",
            item_id=queue_item.id,
            file_path=queue_item.file_path,
        )
        return queue_item

    async def hold_files_for_review(
        self,
        file_paths: Iterable[str],
        reason: str,
        ingress_path: Optional[str] = None,
    ) -> List[IngressQueueItem]:
        """Queue files that must wait for a person, whatever the matcher finds.

        Each video file is added (or re-queued) as ``pending`` with
        ``parsed_info[HOLD_REASON_KEY]`` set before the processor can pick it
        up; processing then matches it and stops at ``needs_review`` with the
        proposal pre-filled. Non-video files are skipped as usual.
        """
        held: List[IngressQueueItem] = []
        for file_path in file_paths:
            item = self.add_manual_file(file_path, ingress_path=ingress_path)
            if item is None:
                continue
            with self.lock:
                parsed_info = dict(item.parsed_info or {})
                parsed_info[HOLD_REASON_KEY] = reason
                item.parsed_info = parsed_info
            await self._persist_queue_item(item)
            held.append(item)
        if held:
            logger.info("Files queued and held for review", count=len(held), reason=reason)
        return held

    async def process_next_item(self) -> Optional[IngressQueueItem]:
        """Process the next pending item and update status."""
        with self.lock:
            candidate = self._get_next_pending_item()
            if candidate is None:
                return None

            # Claimed until this run has saved its result, through matching and any auto-filing: a
            # person's accept or assign of the same file waits for it (409) instead of racing it.
            self._claimed_ids.add(candidate.id)
            candidate.status = QUEUE_PROCESSING
            candidate.attempts += 1
            candidate.last_attempt = time.time()
            stale_keys = self._item_proposal_keys(candidate)

        try:
            return await self._process_claimed_item(candidate, stale_keys)
        finally:
            self.release_claim(candidate)

    async def _process_claimed_item(
        self, candidate: IngressQueueItem, stale_keys: Set[Tuple[Any, ...]]
    ) -> IngressQueueItem:
        start_time = time.time()
        try:
            if not self._is_video_file_path(candidate.file_path):
                with self.lock:
                    candidate.parsed_info = {"skipped": True, "reason": "non_video_companion"}
                    candidate.confidence_score = 0
                    candidate.best_match = None
                    candidate.match_candidates = []
                    candidate.status = QUEUE_COMPLETED
                    candidate.last_error = None
                    candidate.processed_at = time.time()

                await self._persist_queue_item(candidate)

                await self._record_history_event(
                    candidate,
                    "skipped_non_video_companion",
                    {
                        "skipped_reason": "non_video_companion",
                        "duration_ms": int((time.time() - start_time) * 1000),
                    },
                )
                return candidate

            # Everything below that reads the NAS (MediaInfo, folder listings) or calls OMDb/TMDB runs in a
            # worker thread: on the event loop it stalled every request while a file was matched.
            if candidate.media_duration_ms is None:
                candidate.media_duration_ms = await asyncio.to_thread(_get_file_duration, candidate.file_path)

            source_root = self._resolve_source_root(candidate)
            context_folder_name = os.path.basename(source_root.rstrip(os.sep)) or os.path.basename(os.path.dirname(candidate.file_path))
            parsed_info = self.parser.parse_filename(
                candidate.file_name,
                folder_name=context_folder_name,
                file_path=candidate.file_path,
            ).to_dict()
            existing_override = (candidate.parsed_info or {}).get("classification_override") or candidate.classification_override
            if existing_override in VALID_CLASSIFICATION_OVERRIDES:
                parsed_info["classification_override"] = existing_override
                candidate.classification_override = existing_override
            hold_reason = (candidate.parsed_info or {}).get(HOLD_REASON_KEY)
            if hold_reason:
                parsed_info[HOLD_REASON_KEY] = hold_reason

            inferred_media_type = await asyncio.to_thread(self._infer_source_media_type, source_root)
            if inferred_media_type == "episode":
                parsed_info["media_type"] = "episode"
            # What the ripper declared this file to be (title ids, episode, feature or extra) beats
            # anything read back out of its name.
            rip_declaration = await self._rip_declaration_for(candidate, source_root)
            rip_review_reason: Optional[str] = None
            if rip_declaration is not None:
                from services import rip_records
                rip_review_reason = rip_records.apply_declaration(
                    parsed_info,
                    rip_declaration,
                    media_duration_ms=candidate.media_duration_ms,
                    keep_classification=existing_override in VALID_CLASSIFICATION_OVERRIDES,
                    previous=candidate.parsed_info,
                    hold_extras=settings.ingress_hold_rip_extras,
                )
                declared_class = parsed_info.get("classification_override")
                if declared_class in VALID_CLASSIFICATION_OVERRIDES:
                    candidate.classification_override = declared_class
            # A disc-set folder ("Top Gun D2 (1986)", "The.Matrix.Disc.2") needs nothing here: the
            # parser strips the disc marker from the title and reports it as disc_number.
            # A folder of MakeMKV track files (B1_t00.mkv ...) that is a TV disc
            # rip is matched as a set: series from the folder, episodes from
            # track order and durations. Such a mapping is a guess, so it is
            # always held for review with the proposal pre-filled.
            track_result = await asyncio.to_thread(self._match_track_set, candidate, parsed_info)
            force_review_reason: Optional[str] = None
            if track_result is not None:
                match_result, parsed_info["track_mapping"], force_review_reason = track_result
            else:
                parsed_info.pop("track_mapping", None)
                # The matcher compares the file duration with the provider runtime;
                # it is passed alongside, not stored in parsed_info.
                match_result = await asyncio.to_thread(
                    self._run_matcher, {**parsed_info, "media_duration_ms": candidate.media_duration_ms}
                )
            # A held file is matched (so the proposal is pre-filled) but never
            # auto-assigned: the same forced-review path as a track-set guess.
            if hold_reason and not force_review_reason:
                force_review_reason = f"held for review: {hold_reason}"
            if rip_review_reason and not force_review_reason:
                force_review_reason = rip_review_reason
            # Matched on the folder title alone (no runtime check), so never auto-assigned.
            if (
                not force_review_reason
                and track_result is None
                # A declared extra is known to be one; there is no title guess to distrust.
                and rip_declaration is None
                and (match_result or {}).get("best_match")
                and AutoMatcherService.titled_by_folder_only(parsed_info)
            ):
                force_review_reason = "extra or later disc of a set: matched on the folder title, runtime not compared"
            best_match = match_result.get("best_match") if match_result else None
            has_best_match = isinstance(best_match, dict) and bool(best_match)
            if has_best_match and rip_declaration is not None:
                best_match.setdefault("score_breakdown", []).append({
                    "rule": "ripper_manifest",
                    "points": 0,
                    "note": (
                        f"declared when ripped (rip {str(rip_declaration.get('rip_id'))[:8]}, "
                        f"disc title {rip_declaration.get('title_index')})"
                    ),
                })
            ambiguous = bool(match_result.get("ambiguous")) if match_result else False

            # `confidence_score` is the *match* confidence only. How well the filename
            # parsed is a different number and lives in parsed_info["parse_quality"];
            # the two used to share this column, which made unmatched files look like
            # 85% matches in the review UI.
            parsed_info["parse_quality"] = self._calculate_confidence(parsed_info)
            best_match_dict: Dict[str, Any] = dict(best_match) if has_best_match and best_match else {}
            confidence_score: Optional[int] = None
            if has_best_match:
                confidence_score = best_match_dict.get("confidence_score")
                if confidence_score is None:
                    confidence_score = 0

            review_reason: Optional[str] = None
            if force_review_reason:
                review_reason = force_review_reason
            elif not has_best_match:
                status_value = (match_result or {}).get("status")
                if status_value == "no_title":
                    review_reason = "no title could be parsed from the filename or folders"
                elif status_value in ("matcher_unavailable", "matcher_failed"):
                    review_reason = f"metadata lookup unavailable ({status_value})"
                else:
                    review_reason = f"no metadata match for '{parsed_info.get('title') or ''}'"
            elif ambiguous:
                review_reason = "ambiguous match: " + (
                    next(
                        (e.get("note") for e in reversed(best_match_dict.get("score_breakdown") or [])
                         if e.get("rule") == "ambiguous"),
                        "runner-up candidate scored within the margin",
                    )
                    or ""
                )
            elif confidence_score is not None and confidence_score < self.auto_assign_threshold:
                review_reason = f"confidence {confidence_score} below threshold {self.auto_assign_threshold}"
            if review_reason:
                parsed_info["review_reason"] = review_reason
            else:
                parsed_info.pop("review_reason", None)
            if ambiguous:
                parsed_info["ambiguous_match"] = True
            else:
                parsed_info.pop("ambiguous_match", None)

            with self.lock:
                candidate.parsed_info = parsed_info
                candidate.confidence_score = confidence_score
                candidate.best_match = best_match
                candidate.match_candidates = (
                    match_result.get("candidates", []) if match_result else []
                )
                # The proposal depends on every item grouped with this one (main
                # feature versus special feature), so it is recomputed for the
                # whole group below and stored. Drop the one from the last run.
                candidate.proposed_path = None
                self._proposal_matches.pop(candidate.id, None)
                candidate.status = (
                    QUEUE_AUTO_ASSIGNED
                    if has_best_match
                    and not ambiguous
                    and not force_review_reason
                    and confidence_score is not None
                    and confidence_score >= self.auto_assign_threshold
                    else QUEUE_NEEDS_REVIEW
                )
                candidate.processed_at = time.time()

            # Classify before auto-assignment so assist mode can shape the path.
            if (
                has_best_match
                and self.ai_classifier is not None
                and self.ai_classifier.runs_automatically
            ):
                # The first file of a folder classifies the whole folder; its siblings reuse that answer
                # unless the folder has gained files since (a CPU decider takes seconds per folder).
                await self.refresh_ai_classification(candidate.id, force=False)

            if candidate.status == QUEUE_AUTO_ASSIGNED and self.assignment_orchestrator:
                assignment_result = await self._attempt_auto_assignment(candidate)
                with self.lock:
                    if assignment_result:
                        candidate.assignment_id = assignment_result.get("assignment_id")
                        candidate.proposed_path = self._extract_organized_path(assignment_result)
                        if assignment_result.get("organized"):
                            candidate.status = QUEUE_COMPLETED
                        organization_result = assignment_result.get("organization_result")
                        if organization_result and not organization_result.get("success"):
                            candidate.last_error = organization_result.get("error")

                if assignment_result and assignment_result.get("organized"):
                    await self._finalize_source_folder(candidate)

            await self._store_proposals_safely(
                stale_keys | self._item_proposal_keys(candidate),
                skip_persist={candidate.id},
            )
            await self._persist_queue_item(candidate)

            event_name = "proposal_generated" if candidate.best_match else "item_processed"
            await self._record_history_event(
                candidate,
                event_name,
                {
                    "duration_ms": int((time.time() - start_time) * 1000),
                },
            )

            return candidate
        except Exception as exc:
            with self.lock:
                candidate.status = QUEUE_FAILED
                candidate.last_error = str(exc)
                candidate.processed_at = time.time()

            await self._store_proposals_safely(
                stale_keys | self._item_proposal_keys(candidate),
                skip_persist={candidate.id},
            )
            await self._persist_queue_item(candidate)

            await self._record_history_event(
                candidate,
                "processing_failed",
                {
                    "error": str(exc),
                    "duration_ms": int((time.time() - start_time) * 1000),
                },
            )

            logger.error(
                "Ingress queue item processing failed",
                item_id=candidate.id,
                file_path=candidate.file_path,
                error=str(exc),
            )
            return candidate

    async def retry_item(
        self,
        item_id: str,
        history_extra: Optional[Dict[str, Any]] = None,
    ) -> Optional[IngressQueueItem]:
        """Retry a failed queue item by placing it back into pending state."""
        await self.hydrate_item(item_id)
        with self.lock:
            item = self.items_by_id.get(item_id)
            if item is None or item.status in QUEUE_TERMINAL_STATUSES:
                return None
            self.claim_locked(item)

            item.status = QUEUE_PENDING
            item.last_error = None

        try:
            await self._persist_queue_item(item)
            if history_extra is not None:
                await self._record_history_event(item, "retry_requested", history_extra)
        finally:
            self.release_claim(item)
        return item

    async def mark_ignored(
        self,
        item_id: str,
        history_extra: Optional[Dict[str, Any]] = None,
    ) -> Optional[IngressQueueItem]:
        """Move a queue item to the terminal ignored status (excluded from pending and auto-retry)."""
        await self.hydrate_item(item_id)
        with self.lock:
            item = self.items_by_id.get(item_id)
            if item is None:
                return None
            # process_next_item (or another action) still holds this object and would overwrite `ignored`
            # (and may organize the file) when it persists; refuse rather than lose the reviewer's decision.
            self.claim_locked(item)

            item.status = QUEUE_IGNORED
            item.processed_at = time.time()
            # An ignored file has no destination, and it frees its numbered slot
            # (Special Feature N, Version N) for the rest of its group.
            stale_keys = self._item_proposal_keys(item)
            item.proposed_path = None
            for name, value in self._role_hints(None, None).items():
                setattr(item, name, value)
            self._proposal_matches.pop(item.id, None)

        try:
            await self._store_proposals_safely(stale_keys, skip_persist={item.id})
            await self._persist_queue_item(item)
            await self._record_history_event(item, "item_ignored", dict(history_extra or {}))
        finally:
            self.release_claim(item)
        return item

    def get_retry_candidate_ids(
        self,
        now: Optional[float] = None,
        max_attempts: int = 3,
        min_seconds_since_attempt: float = 300.0,
    ) -> List[str]:
        """Return ids eligible for automatic retry; terminal statuses (completed, ignored) never retry."""
        reference = time.time() if now is None else now
        with self.lock:
            candidates: List[str] = []
            for item_id in self.item_order:
                item = self.items_by_id[item_id]
                if item.status in QUEUE_TERMINAL_STATUSES or item.status != QUEUE_FAILED:
                    continue
                if (item.attempts or 0) >= max_attempts:
                    continue
                if item.last_attempt is not None and reference - item.last_attempt <= min_seconds_since_attempt:
                    continue
                candidates.append(item.id)
            return candidates

    async def hydrate_item(self, item_id: str) -> Optional[Dict[str, Any]]:
        """Return the queue item payload, loading the persisted row when the queue lost it (restart)."""
        with self.lock:
            tracked = self.items_by_id.get(item_id)
            if tracked is not None:
                return tracked.to_dict()
        if self.db_session_factory is None:
            return None

        try:
            async with self.db_session_factory() as session:
                row = (
                    await session.execute(
                        select(DBIngressQueueItem).where(DBIngressQueueItem.id == item_id).limit(1)
                    )
                ).scalars().first()
        except Exception as exc:
            logger.warning("Failed to hydrate ingress queue item", item_id=item_id, error=str(exc))
            return None

        if row is None:
            return None

        self.hydrate_items([row])
        return self.get_item(item_id)

    async def load_persisted_paths(self) -> int:
        """Index every persisted row's file_path → (id, status), newest row per path winning.

        Run once at startup, before the watcher starts: the in-memory queue starts empty, so without
        this a re-detected file would get a new row, and an ignored file would come back as pending.
        """
        if self.db_session_factory is None:
            return 0
        async with self.db_session_factory() as session:
            rows = (
                await session.execute(
                    select(
                        DBIngressQueueItem.file_path, DBIngressQueueItem.id, DBIngressQueueItem.status,
                        DBIngressQueueItem.last_error,
                    )
                    .order_by(DBIngressQueueItem.queued_at, DBIngressQueueItem.id)
                )
            ).all()
        index = {  # later rows win
            str(path): (
                str(row_id),
                PATH_INDEX_GONE
                if status == QUEUE_IGNORED and last_error == self.MISSING_CLEARED_NOTE
                else str(status),
            )
            for path, row_id, status, last_error in rows
        }
        with self.lock:
            for path, entry in index.items():
                self.persisted_paths.setdefault(path, entry)  # a live save since startup is newer
        logger.info("Ingress queue path index loaded", paths=len(index))
        return len(index)

    def hydrate_items(self, rows: Iterable[Any]) -> int:
        """Rebuild in-memory queue items from persisted rows; live state is never overwritten."""
        hydrated = 0
        with self.lock:
            for row in rows:
                payload = queue_item_from_row(row)
                if payload is None or payload["id"] in self.items_by_id:
                    continue
                item = IngressQueueItem(**{key: value for key, value in payload.items() if key in QUEUE_ITEM_FIELDS})
                self.items_by_id[item.id] = item
                self.item_order.append(item.id)
                self.path_to_item_id.setdefault(item.file_path, item.id)
                hydrated += 1

        if hydrated:
            logger.info("Ingress queue items hydrated from persisted rows", count=hydrated)
        return hydrated

    async def update_classification(
        self,
        item_id: str,
        classification: Optional[str],
        history_extra: Optional[Dict[str, Any]] = None,
    ) -> Optional[IngressQueueItem]:
        """Override the proposed queue classification before acceptance."""
        await self.hydrate_item(item_id)
        normalized = (classification or "").strip().lower()
        if normalized in ("", "auto", "default", "clear"):
            normalized = None
        elif normalized not in VALID_CLASSIFICATION_OVERRIDES:
            raise ValueError(f"Unsupported classification override: {classification}")

        with self.lock:
            item = self.items_by_id.get(item_id)
            if item is None:
                return None

            item.classification_override = normalized
            parsed_info = dict(item.parsed_info or {})
            if normalized is None:
                parsed_info.pop("classification_override", None)
            else:
                parsed_info["classification_override"] = normalized
            item.parsed_info = parsed_info

        if item.media_duration_ms is None and item.best_match:
            item.media_duration_ms = _get_file_duration(item.file_path)
        # An override changes this item's role and with it the numbering of
        # every item it is grouped with.
        await self._store_proposals(
            self._item_proposal_keys(item),
            skip_persist={item.id},
        )
        await self._persist_queue_item(item)
        ai_classification = (item.parsed_info or {}).get("ai_classification") or {}
        await self._record_history_event(
            item,
            "classification_updated",
            {
                "classification_override": normalized,
                "ai_label": ai_classification.get("label"),
                "ai_confidence": ai_classification.get("confidence"),
                **(history_extra or {}),
            },
        )
        return item

    @staticmethod
    def is_held_extra(item: IngressQueueItem) -> bool:
        """A ripped extra waiting in review for a person to confirm its type."""
        parsed_info = item.parsed_info or {}
        return (
            item.status == QUEUE_NEEDS_REVIEW
            and bool(parsed_info.get("extras_category") or (parsed_info.get("rip") or {}).get("content_type"))
            and parsed_info.get("classification_override") == "special_feature"
            and isinstance(parsed_info.get("rip"), dict)
            and not parsed_info.get("extras_confirmed")
        )

    def held_extras(self) -> List[Dict[str, Any]]:
        """The ripped extras waiting for their type to be confirmed, newest first."""
        with self.lock:
            items = [self.items_by_id[item_id] for item_id in self.item_order]
            held = [self._item_view(item) for item in items if self.is_held_extra(item)]
        return sorted(held, key=lambda view: view.get("detected_at") or 0, reverse=True)

    async def set_extras_category(
        self,
        item_id: str,
        category: Optional[str],
        confirmed: bool = False,
    ) -> Optional[IngressQueueItem]:
        """Set the type of a held extra and re-propose its library name; ``confirmed`` also
        marks the type as checked by a person, so the item is no longer held for it.

        Raises ValueError for an unknown category, or when confirming an extra with no type.
        """
        from services.extras_taxonomy import CATEGORIES

        if category is not None and category not in CATEGORIES:
            raise ValueError(f"Unknown category: {category}")
        await self.hydrate_item(item_id)
        with self.lock:
            item = self.items_by_id.get(item_id)
            if item is None:
                return None
            parsed_info = dict(item.parsed_info or {})
            if category:
                parsed_info["extras_category"] = category
            if confirmed:
                if parsed_info.get("extras_category") not in CATEGORIES:
                    raise ValueError("Cannot confirm an extra with no category set")
                parsed_info["extras_confirmed"] = True
            item.parsed_info = parsed_info

        await self._store_proposals(self._item_proposal_keys(item), skip_persist={item.id})
        await self._persist_queue_item(item)
        await self._record_history_event(
            item,
            "extras_category_updated",
            {"extras_category": (item.parsed_info or {}).get("extras_category"), "confirmed": confirmed},
        )
        return item

    @staticmethod
    def _ai_title_key(best_match: Dict[str, Any]) -> Tuple[str, Any]:
        return (str(best_match.get("title") or "").strip().lower(), best_match.get("year"))

    def _ai_group_members(self, item: IngressQueueItem) -> List[IngressQueueItem]:
        """Items from the same source folder that belong to the item's title.

        Unmatched siblings, and siblings matched only to generic companion
        labels ("Extras", "Special Features"), are included so the model sees
        the whole disc. Caller must hold self.lock.
        """
        source_root = self._resolve_source_root(item)
        title_key = self._ai_title_key(item.best_match or {})
        members = [item]
        for other_id in self.item_order:
            other = self.items_by_id[other_id]
            if other.id == item.id or other.status in (QUEUE_COMPLETED, QUEUE_FAILED, QUEUE_IGNORED, QUEUE_DISMISSED):
                continue
            if not self._is_video_file_path(other.file_path):
                continue
            if self._resolve_source_root(other) != source_root:
                continue
            other_match = other.best_match or {}
            if (
                other_match
                and self._ai_title_key(other_match) != title_key
                and not self.parser.is_generic_companion_label(other_match.get("title") or "")
            ):
                continue
            members.append(other)
        return members

    @staticmethod
    def ai_classifies(best_match: Optional[Dict[str, Any]]) -> bool:
        """The classifier labels movie folders (feature / other cut / bonus). Episodes are numbered from
        their file names and disc track maps instead, so a series folder is never sent to it."""
        media_type = str((best_match or {}).get("media_type") or "movie").lower()
        return media_type not in ("episode", "series", "tv")

    async def _hydrate_source_folder(self, source_root: str) -> int:
        """Load the persisted, still-open queue rows under ``source_root`` into memory."""
        if self.db_session_factory is None or not source_root:
            return 0
        prefix = source_root.rstrip("/\\") + os.sep
        try:
            async with self.db_session_factory() as session:
                rows = (
                    await session.execute(
                        select(DBIngressQueueItem)
                        .where(DBIngressQueueItem.file_path.startswith(prefix, autoescape=True))
                        .where(DBIngressQueueItem.status.notin_(
                            [QUEUE_COMPLETED, QUEUE_FAILED, QUEUE_IGNORED, QUEUE_DISMISSED]
                        ))
                        .limit(500)
                    )
                ).scalars().all()
        except Exception as exc:
            logger.warning("Failed to hydrate ingest folder for AI classification", source_root=source_root,
                           error=str(exc))
            return 0
        return self.hydrate_items(rows)

    async def refresh_ai_classification(self, item_id: str, force: bool = True) -> Dict[str, Dict[str, Any]]:
        """Ask the decision model to classify the item's folder group.

        Each answer is stored as parsed_info["ai_classification"] on the group's
        items. Returns item_id -> classification, or {} when skipped or failed;
        failures are logged and recorded but never interrupt ingest. With
        ``force=False`` (automatic ingest) a folder whose every file already has an
        answer computed over the same number of files is not asked again.
        """
        if self.ai_classifier is None:
            return {}

        # The in-memory queue starts empty after a restart, so a folder reviewed days later may only be
        # partly loaded: bring the item and every persisted sibling in its source folder in first.
        await self.hydrate_item(item_id)
        with self.lock:
            anchor = self.items_by_id.get(item_id)
        if anchor is not None:
            await self._hydrate_source_folder(self._resolve_source_root(anchor))

        with self.lock:
            item = self.items_by_id.get(item_id)
            if item is None or not isinstance(item.best_match, dict) or not item.best_match:
                return {}
            best_match = dict(item.best_match)
            if not self.ai_classifies(best_match):
                return {}
            members = self._ai_group_members(item)
            if not force:
                answers = [(m.parsed_info or {}).get("ai_classification") for m in members]
                if all(isinstance(a, dict) and a.get("group_size") == len(members) for a in answers):
                    return {m.id: a for m, a in zip(members, answers)}

        for member in members:
            if member.media_duration_ms is None:
                member.media_duration_ms = await asyncio.to_thread(_get_file_duration, member.file_path)

        main_exists, _, main_duration_ms, _ = await asyncio.to_thread(self._scan_movie_folder_state, best_match)
        group = [
            {
                "id": member.id,
                "file_name": member.file_name,
                "file_path": member.file_path,
                "media_duration_ms": member.media_duration_ms,
                "file_size": member.file_size,
                "best_match": dict(member.best_match or {}),
            }
            for member in members
        ]
        group[0]["best_match"] = best_match

        try:
            results = await self.ai_classifier.classify_group(group, main_exists, main_duration_ms)
        except Exception as exc:  # never let the AI break ingest
            logger.warning("AI classification failed", item_id=item_id, error=str(exc))
            await self._record_history_event(item, "ai_classification_failed", {"error": str(exc)})
            return {}

        updated: List[IngressQueueItem] = []
        with self.lock:
            for member in members:
                result = results.get(member.id)
                if result is None:
                    continue
                parsed_info = dict(member.parsed_info or {})
                parsed_info["ai_classification"] = result
                member.parsed_info = parsed_info
                updated.append(member)

        for member in updated:
            await self._persist_queue_item(member)
        await self._record_history_event(
            item,
            "ai_classified",
            {
                "ai_mode": self.ai_classifier.mode,
                "ai_group": {
                    member_id: {"label": r["label"], "confidence": r["confidence"]}
                    for member_id, r in results.items()
                },
            },
        )
        return results

    async def get_ai_agreement_report(self, limit: int = 5000) -> Dict[str, Any]:
        """Compare stored AI labels with the manual corrections made in review.

        Every manual override is a case where the heuristic got it wrong (or the
        user changed their mind), so "agreed" counts corrections the AI had
        already proposed, i.e. clicks assist mode would have saved.
        """
        history = await self.get_processing_history_persisted(limit=limit)
        latest: Dict[str, Dict[str, Any]] = {}
        for event in history:
            if event.get("event") != "classification_updated" or not event.get("classification_override"):
                continue
            latest[str(event.get("item_id"))] = event

        min_confidence = self.ai_classifier.min_confidence if self.ai_classifier else None
        cases: List[Dict[str, Any]] = []
        for event in latest.values():
            ai_label = event.get("ai_label")
            ai_confidence = event.get("ai_confidence")
            if ai_label is None:
                ai = (event.get("parsed_info") or {}).get("ai_classification") or {}
                ai_label, ai_confidence = ai.get("label"), ai.get("confidence")
            cases.append({
                "item_id": event.get("item_id"),
                "file_name": event.get("file_name"),
                "human_label": event.get("classification_override"),
                "ai_label": ai_label,
                "ai_confidence": ai_confidence,
                "agreed": ai_label == event.get("classification_override") if ai_label else None,
            })

        with_ai = [c for c in cases if c["ai_label"]]
        confident = [
            c for c in with_ai
            if min_confidence is not None and (c["ai_confidence"] or 0) >= min_confidence
        ]
        return {
            "manual_corrections": len(cases),
            "corrections_with_ai_label": len(with_ai),
            "ai_agreed": sum(1 for c in with_ai if c["agreed"]),
            "confident_ai_labels": len(confident),
            "confident_ai_agreed": sum(1 for c in confident if c["agreed"]),
            "min_confidence": min_confidence,
            "cases": cases,
        }

    # ------------------------------------------------------------------
    # Content verification (services/content_verifier.py): advisory only
    # ------------------------------------------------------------------

    async def refresh_content_verification(self, item_id: str, force: bool = True) -> Optional[Dict[str, Any]]:
        """Check the item's proposed match against the file itself and store the result.

        The result goes to parsed_info["content_verification"]; status, match and path are never
        touched. Returns the result, or None when the file cannot be checked (gone, not a video,
        unreadable, model down). With ``force=False`` a result computed for the current match is reused.
        """
        if self.content_verifier is None:
            return None
        await self.hydrate_item(item_id)
        with self.lock:
            item = self.items_by_id.get(item_id)
            if item is None:
                return None
            snapshot = item.to_dict()
        stored = (snapshot.get("parsed_info") or {}).get("content_verification")
        if not force and is_current(stored, snapshot):
            return stored
        if not self._is_video_file_path(item.file_path) or not os.path.exists(item.file_path):
            return None
        if not snapshot.get("media_duration_ms"):
            item.media_duration_ms = await asyncio.to_thread(_get_file_duration, item.file_path)
            snapshot["media_duration_ms"] = item.media_duration_ms

        try:
            result = await self.content_verifier.verify(snapshot)
        except Exception as exc:  # advisory: a failed check must never disturb the queue
            logger.warning("Content verification failed", item_id=item_id, error=str(exc))
            await self._record_history_event(item, "content_verification_failed", {"error": str(exc)})
            return None

        with self.lock:
            # The match may have changed while the file was being read; the result records the one it judged.
            parsed_info = dict(item.parsed_info or {})
            parsed_info["content_verification"] = result
            item.parsed_info = parsed_info
        await self._persist_queue_item(item)
        await self._record_history_event(
            item,
            "content_verified",
            {"content_verdict": result["verdict"], "content_suggested": result.get("suggested")},
        )
        return result

    async def _queue_rows(self, columns: Tuple[Any, ...], where: Any, limit: int) -> List[Any]:
        if self.db_session_factory is None:
            return []
        async with self.db_session_factory() as session:
            return list((await session.execute(select(*columns).where(where).limit(limit))).all())

    async def content_verify_candidates(self, limit: int, exclude: Optional[Set[str]] = None) -> List[str]:
        """Review items to check next: no current result, and the file still exists.

        Films and unknowns with a match first, then those without, then episodes. Queue rows
        outlive files that were moved by hand, so every path is tested on disk.
        """
        exclude = exclude or set()
        rows: List[Dict[str, Any]] = []
        try:
            for row_id, path, parsed_info, best_match in await self._queue_rows(
                (DBIngressQueueItem.id, DBIngressQueueItem.file_path, DBIngressQueueItem.parsed_info,
                 DBIngressQueueItem.best_match),
                DBIngressQueueItem.status == QUEUE_NEEDS_REVIEW,
                5000,
            ):
                rows.append({"id": str(row_id), "file_path": str(path), "parsed_info": parsed_info or {},
                             "best_match": best_match or {}})
        except Exception as exc:
            logger.warning("Could not list content verification candidates", error=str(exc))
        with self.lock:
            # The live item wins: it may hold a result or a match the row does not have yet.
            live = {item.id: item.to_dict() for item in self.items_by_id.values()}
        rows = [live.pop(row["id"], row) for row in rows]
        rows.extend(item for item in live.values() if item["status"] == QUEUE_NEEDS_REVIEW)
        rows = [row for row in rows if row.get("status", QUEUE_NEEDS_REVIEW) == QUEUE_NEEDS_REVIEW]

        def order(row: Dict[str, Any]) -> int:
            match = row.get("best_match") or {}
            media_type = str(match.get("media_type") or (row.get("parsed_info") or {}).get("media_type") or "")
            series = media_type.lower() in ("episode", "series", "tv")
            return (2 if series else 0) + (0 if match.get("title") else 1)

        picked: List[str] = []
        for row in sorted(rows, key=order):
            if len(picked) >= limit:
                break
            if row["id"] in exclude or is_current((row.get("parsed_info") or {}).get("content_verification"), row):
                continue
            if not self._is_video_file_path(row["file_path"]):
                continue
            if await asyncio.to_thread(os.path.exists, row["file_path"]):
                picked.append(row["id"])
        return picked

    async def get_content_verify_report(self) -> Dict[str, Any]:
        """Verdicts so far, and how each compares with what a reviewer later did.

        "kept" means the item was completed with the match that was judged; "changed" means the
        match is different now. A veto on a kept match is a false alarm; a confirm on a changed
        one is a miss.
        """
        rows = await self._queue_rows(
            (DBIngressQueueItem.id, DBIngressQueueItem.file_name, DBIngressQueueItem.status,
             DBIngressQueueItem.parsed_info, DBIngressQueueItem.best_match),
            DBIngressQueueItem.parsed_info.has_key("content_verification"),  # noqa: W601 (JSONB operator)
            20000,
        )
        verdicts: Dict[str, Dict[str, int]] = {}
        cases: List[Dict[str, Any]] = []
        for row_id, file_name, status, parsed_info, best_match in rows:
            result = (parsed_info or {}).get("content_verification") or {}
            verdict = result.get("verdict")
            if not verdict:
                continue
            current = claim_of({"best_match": best_match or {}, "parsed_info": parsed_info or {}})
            if current != result.get("claim"):
                outcome = "changed"
            elif status == QUEUE_COMPLETED:
                outcome = "kept"
            else:
                outcome = "open"
            bucket = verdicts.setdefault(verdict, {"total": 0, "kept": 0, "changed": 0, "open": 0})
            bucket["total"] += 1
            bucket[outcome] += 1
            if outcome != "open" or verdict in ("veto", "suggest"):
                cases.append({
                    "item_id": str(row_id), "file_name": file_name, "status": status, "verdict": verdict,
                    "outcome": outcome, "claim": result.get("claim"), "current": current,
                    "suggested": result.get("suggested"), "evidence": result.get("evidence"),
                })
        return {"verified": sum(b["total"] for b in verdicts.values()), "verdicts": verdicts, "cases": cases[:500]}

    async def mark_complete(
        self,
        item_id: str,
        history_extra: Optional[Dict[str, Any]] = None,
        manual_action: bool = False,
    ) -> Optional[IngressQueueItem]:
        """Mark an item complete and attempt organization to Jellyfin.

        Routes that receive a person's accept pass ``manual_action=True``.
        """
        await self.hydrate_item(item_id)
        with self.lock:
            item = self.items_by_id.get(item_id)
            if item is None:
                return None
            self.claim_locked(item)
            stale_keys = self._item_proposal_keys(item)
            # Shown as `processing` while it organizes. Every path out of _complete_claimed_item sets
            # the final status (completed or failed).
            item.status = QUEUE_PROCESSING

        try:
            return await self._complete_claimed_item(item, stale_keys, history_extra, manual_action)
        finally:
            self.release_claim(item)

    async def _complete_claimed_item(
        self,
        item: IngressQueueItem,
        stale_keys: Set[Tuple[Any, ...]],
        history_extra: Optional[Dict[str, Any]],
        manual_action: bool,
    ) -> IngressQueueItem:
        organization_error: Optional[str] = None
        organized = False
        assignment_id: Optional[str] = None
        assignment_result: Optional[Dict[str, Any]] = None  # stays None if the assignment attempt raises

        if self.assignment_orchestrator is not None:
            try:
                assignment_result = await self._attempt_auto_assignment(
                    item,
                    force_organize=True,
                    manual_action=manual_action,
                )
                if assignment_result:
                    assignment_id = assignment_result.get("assignment_id")
                    organized = bool(assignment_result.get("organized"))
                    if not organized:
                        org_result = assignment_result.get("organization_result") or {}
                        organization_error = org_result.get("error") or (
                            "Organization did not complete successfully"
                        )
                else:
                    organization_error = "Unable to create assignment for this queue item"
            except Exception as exc:
                organization_error = str(exc)

            if assignment_id:
                item.assignment_id = assignment_id
            # Record where the file actually went before cleaning up the source
            # folder: the cleanup merges leftover files next to it.
            organized_path = self._extract_organized_path(assignment_result) if assignment_result else None
            if organized_path:
                item.proposed_path = organized_path

            if organized:
                try:
                    await self._finalize_source_folder(item)
                except Exception as exc:
                    # The file is organized; a cleanup error must not leave the item claimed.
                    logger.warning("Source folder cleanup failed after organizing", item_id=item.id, error=str(exc))

        # Always settle the final status (this used to sit inside the orchestrator branch, so without an
        # orchestrator the item kept whatever status it had; now it would stay claimed as `processing`).
        with self.lock:
            if self.assignment_orchestrator is None:
                # Backward-compatible behavior when no orchestrator is configured.
                item.status = QUEUE_COMPLETED
                item.last_error = None
            elif organized:
                item.status = QUEUE_COMPLETED
                item.last_error = None
            else:
                item.status = QUEUE_FAILED
                item.last_error = organization_error or "Failed to organize accepted file"
            item.processed_at = time.time()

        await self._store_proposals_safely(
            stale_keys | self._item_proposal_keys(item),
            skip_persist={item.id},
        )
        await self._persist_queue_item(item)
        await self._record_history_event(
            item,
            "accepted_assignment",
            {
                "organized": organized,
                "organization_error": organization_error,
                **(history_extra or {}),
            },
        )
        return item

    # Items a human dismissed must never be picked up by the automatic retry loop
    # (which re-queues `failed` items with fewer than this many attempts).
    MANUAL_FAILURE_ATTEMPTS = 3

    async def mark_failed(self, item_id: str, reason: str) -> Optional[IngressQueueItem]:
        """Mark an item as failed with a reason. Durable: not subject to auto-retry."""
        await self.hydrate_item(item_id)
        with self.lock:
            item = self.items_by_id.get(item_id)
            if item is None:
                return None
            self.claim_locked(item)

            item.status = QUEUE_FAILED
            item.last_error = reason
            item.attempts = max(item.attempts, self.MANUAL_FAILURE_ATTEMPTS)
            item.last_attempt = time.time()
            item.processed_at = time.time()

        try:
            await self._persist_queue_item(item)

            await self._record_history_event(
                item,
                "marked_failed",
                {
                    "error": reason,
                },
            )
        finally:
            self.release_claim(item)
        return item

    async def restore_item(self, item_id: str) -> Optional[IngressQueueItem]:
        """Put an ignored or dismissed file back in the Inbox (``pending``, so it is matched again).

        Raises ``ValueError`` for any other status and ``FileNotFoundError`` when the
        file is no longer in the ingest folder: there is nothing to bring back.
        """
        await self.hydrate_item(item_id)
        with self.lock:
            item = self.items_by_id.get(item_id)
            if item is None:
                return None
            if item.status not in (QUEUE_IGNORED, QUEUE_DISMISSED):
                raise ValueError(
                    f"Only an ignored or dismissed file can be put back (this one is '{item.status}')"
                )
            if not os.path.exists(item.file_path):
                raise FileNotFoundError(f"The file is no longer in the ingest folder: {item.file_path}")
            # Held until the row is saved: the processor must not pick up the `pending` it is about to be.
            self.claim_locked(item)
            previous = item.status
            item.status = QUEUE_PENDING
            item.last_error = None
            item.processed_at = None
            if item.id not in self.item_order:
                self.item_order.append(item.id)
            self.path_to_item_id[item.file_path] = item.id

        try:
            await self._persist_queue_item(item)
            await self._record_history_event(item, "restored", {"previous_status": previous})
        finally:
            self.release_claim(item)
        return item

    async def dismiss_item(self, item_id: str) -> Optional[IngressQueueItem]:
        """Set an item aside (status ``dismissed``). Never retried automatically; Retry brings it back."""
        await self.hydrate_item(item_id)
        with self.lock:
            item = self.items_by_id.get(item_id)
            if item is None:
                return None
            self.claim_locked(item)
            item.status = QUEUE_DISMISSED
            item.last_error = None
            item.processed_at = time.time()

        try:
            await self._persist_queue_item(item)
            await self._record_history_event(item, "dismissed", {})
        finally:
            self.release_claim(item)
        return item

    async def manual_assign_item(
        self,
        item_id: str,
        match_payload: Dict[str, Any],
        organize_now: bool = False,
        manual_action: bool = False,
    ) -> Optional[IngressQueueItem]:
        """Manually assign a queue item to explicit media and optionally organize now.

        The manual-assign route passes ``manual_action=True``.
        """
        await self.hydrate_item(item_id)
        with self.lock:
            item = self.items_by_id.get(item_id)
            if item is None:
                return None
            # Held through the organize below: the auto-processor working on the same file (or a second
            # assign) would otherwise file it twice or overwrite this decision.
            self.claim_locked(item)
            stale_keys = self._item_proposal_keys(item)

        try:
            return await self._manual_assign_claimed_item(
                item, stale_keys, match_payload, organize_now, manual_action
            )
        finally:
            self.release_claim(item)

    async def _manual_assign_claimed_item(
        self,
        item: IngressQueueItem,
        stale_keys: Set[Tuple[Any, ...]],
        match_payload: Dict[str, Any],
        organize_now: bool,
        manual_action: bool,
    ) -> IngressQueueItem:
        media_type = match_payload.get("media_type") or "movie"
        _valid_types = ("movie", "episode", "series", "documentary", "live_performance")
        if media_type not in _valid_types:
            media_type = "movie"

        if media_type in ("episode", "series"):
            normalized_media_type = "episode"
        elif media_type == "documentary":
            normalized_media_type = "documentary"
        elif media_type == "live_performance":
            normalized_media_type = "live_performance"
        else:
            normalized_media_type = "movie"

        unknown_episode = bool(match_payload.get("unknown_episode"))

        best_match = {
            "source": match_payload.get("source", "manual"),
            "title": match_payload.get("title"),
            "year": match_payload.get("year"),
            "media_type": normalized_media_type,
            "season": None if unknown_episode else match_payload.get("season"),
            "episode": None if unknown_episode else match_payload.get("episode"),
            "episode_end": None,
            "imdb_id": match_payload.get("imdb_id"),
            "media_id": match_payload.get("media_id") or match_payload.get("imdb_id"),
            "confidence_score": 100,
            "match_reason": "manual_assignment",
            "raw_data": match_payload.get("raw_data") or {},
        }

        parsed_info = dict(item.parsed_info or {})
        parsed_episode_before = parsed_info.get("episode")
        parsed_info["media_type"] = normalized_media_type
        # A reviewer decided where this file goes: the hold has done its job.
        parsed_info.pop(HOLD_REASON_KEY, None)
        if normalized_media_type == "episode":
            if unknown_episode:
                parsed_info.pop("season", None)
                parsed_info.pop("episode", None)
                parsed_info["unknown_episode"] = True
            else:
                parsed_info.pop("unknown_episode", None)
                if match_payload.get("season") is not None:
                    parsed_info["season"] = match_payload.get("season")
                if match_payload.get("episode") is not None:
                    parsed_info["episode"] = match_payload.get("episode")
            # The last episode of a multi-episode file. An explicit value (or an
            # explicit None) is the reviewer's; when the caller says nothing, the
            # end read from the name is kept only if the episode is still the same.
            episode = parsed_info.get("episode")
            if "episode_end" in match_payload:
                episode_end = match_payload.get("episode_end")
            elif episode == parsed_episode_before:
                episode_end = parsed_info.get("episode_end")
            else:
                episode_end = None
            if (
                unknown_episode
                or not isinstance(episode_end, int) or not isinstance(episode, int)
                or episode_end <= episode
            ):
                episode_end = None
            if episode_end is None:
                parsed_info.pop("episode_end", None)
            else:
                parsed_info["episode_end"] = episode_end
            best_match["episode_end"] = episode_end
        else:
            parsed_info.pop("episode_end", None)

        with self.lock:
            item.best_match = best_match
            self._proposal_matches.pop(item.id, None)
            item.parsed_info = parsed_info
            item.match_candidates = [best_match]
            item.confidence_score = 100
            item.status = QUEUE_AUTO_ASSIGNED
            item.last_error = None
            item.processed_at = time.time()
            item.unknown_episode_label = os.path.splitext(item.file_name)[0] if unknown_episode else None

        assignment_result = None
        if self.assignment_orchestrator is not None:
            assignment_result = await self._attempt_auto_assignment(
                item,
                force_organize=organize_now,
                manual_action=manual_action,
            )

        with self.lock:
            if assignment_result:
                item.assignment_id = assignment_result.get("assignment_id")
                # Keep the proposal resolved for the assignment when nothing was
                # moved yet; once the file is organized this is where it went.
                item.proposed_path = (
                    self._extract_organized_path(assignment_result) or item.proposed_path
                )
                if organize_now:
                    if assignment_result.get("organized"):
                        item.status = QUEUE_COMPLETED
                    else:
                        item.status = QUEUE_FAILED
                        org_result = assignment_result.get("organization_result") or {}
                        item.last_error = org_result.get("error") or "Manual assignment organization failed"
                else:
                    item.status = QUEUE_COMPLETED
            else:
                item.status = QUEUE_FAILED
                item.last_error = "Manual assignment failed"

        # After the organized path is recorded: the cleanup merges leftover
        # files next to it.
        if assignment_result and assignment_result.get("organized"):
            await self._finalize_source_folder(item)

        await self._store_proposals_safely(
            stale_keys | self._item_proposal_keys(item),
            skip_persist={item.id},
        )
        await self._persist_queue_item(item)

        await self._record_history_event(
            item,
            "manual_assignment",
            {
                "manual_assignment": True,
            },
        )
        return item

    def get_item(self, item_id: str) -> Optional[Dict[str, Any]]:
        with self.lock:
            item = self.items_by_id.get(item_id)
            return self._item_view(item) if item else None

    # ------------------------------------------------------------------
    # Proposed-path helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _sanitize_title(title: str) -> str:
        """Strip characters that are invalid in file/folder names."""
        return PathBuilder.sanitize(title)

    @staticmethod
    def _folder_title(best_match: Dict[str, Any]) -> str:
        """Folder name exactly as the organizer creates it:
        ``Title (Year) [imdbid-ttNNNNNNN]``."""
        return PathBuilder.folder_name(
            best_match.get("title") or "Unknown",
            best_match.get("year"),
            best_match.get("imdb_id"),
        )

    @staticmethod
    def _shows_folder() -> str:
        return settings.folder_tv_shows

    @staticmethod
    def _carry_episode_end(match: Dict[str, Any], parsed_info: Dict[str, Any]) -> None:
        """Give ``match`` the last episode of a multi-episode file (in place).

        The matcher answers with one season/episode; the range a file covers
        is only in ``parsed_info`` (from its name or its rip record). Without
        it the proposed name would be the first episode's alone. The end is
        carried only when it belongs to the episode the match names.
        """
        if match.get("episode_end") is not None:
            return
        try:
            episode = int(match.get("episode"))
            end = int(parsed_info.get("episode_end"))
            if int(parsed_info.get("episode")) != episode:
                return
        except (TypeError, ValueError):
            return
        parsed_season, season = parsed_info.get("season"), match.get("season")
        if parsed_season is not None and season is not None and str(parsed_season) != str(season):
            return
        if end > episode:
            match["episode_end"] = end

    @staticmethod
    def _build_main_path(file_name: str, best_match: Dict[str, Any]) -> str:
        """Proposed path for the main feature file (or an episode)."""
        return PathBuilder.relative_path(PathBuilder.spec_from_match(best_match, file_name, ROLE_MAIN))

    @staticmethod
    def _build_version_path(file_name: str, best_match: Dict[str, Any], version_number: int) -> str:
        """Proposed path for an alternate version of an already-processed movie."""
        return PathBuilder.relative_path(
            PathBuilder.spec_from_match(best_match, file_name, ROLE_VERSION, version_number)
        )

    @staticmethod
    def _build_special_path(file_name: str, best_match: Dict[str, Any], number: int) -> str:
        """Proposed path for an extra / special-feature file. A show's extra keeps
        its own name in the season folder."""
        return PathBuilder.relative_path(
            PathBuilder.spec_from_match(best_match, file_name, ROLE_SPECIAL, number)
        )

    def _scan_movie_folder_state(
        self,
        best_match: Dict[str, Any],
    ) -> Tuple[bool, int, Optional[float], int]:
        """Scan the movie's Jellyfin folder on disk.

        Returns (main_exists, next_special_number, main_duration_ms, next_version_number).
        """
        media_type = (best_match.get("media_type") or "movie").lower()
        folder = self._folder_title(best_match)
        subfolder = {
            "documentary": settings.folder_documentaries,
            "live_performance": settings.folder_live_performances,
        }.get(media_type, settings.folder_movies)
        dest_dir = os.path.join(storage_paths.library_root(), subfolder, folder)
        main_exists = False
        main_duration_ms: Optional[float] = None
        highest_special_number = 0
        highest_version_number = 1  # versions start at 2
        folder_lower = folder.lower()
        video_extensions = {ext.lower() for ext in settings.supported_video_extensions}

        if os.path.isdir(dest_dir):
            try:
                for name in os.listdir(dest_dir):
                    full_path = os.path.join(dest_dir, name)
                    if not os.path.isfile(full_path):
                        continue
                    stem, ext = os.path.splitext(name)
                    if ext.lower() not in video_extensions:
                        continue
                    if stem.lower() == folder_lower:
                        main_exists = True
                        main_duration_ms = _get_file_duration(full_path)
                    special_m = re.match(r"^Special Feature\s+(\d+)$", stem, re.IGNORECASE)
                    if special_m:
                        highest_special_number = max(
                            highest_special_number, int(special_m.group(1))
                        )
                    version_m = re.match(
                        rf"^{re.escape(folder_lower)}\s+-\s+Version\s+(\d+)$",
                        stem.lower(),
                    )
                    if version_m:
                        highest_version_number = max(
                            highest_version_number, int(version_m.group(1))
                        )
            except OSError:
                pass

        return (
            main_exists,
            highest_special_number + 1,
            main_duration_ms,
            highest_version_number + 1,
        )

    def _enrich_proposed_paths(self, items: List[Dict[str, Any]]) -> None:
        """
        Assign proposed_path for each item dict in-place.

        Within each group of items that share the same best_match title+year,
        the file with the longest media duration is considered the main feature.
        If an identically-titled movie already exists on disk:
          - Files with duration >= threshold * existing_duration → Version N
          - Shorter files → Special Feature N
        If no main feature exists yet, the longest file becomes the main feature
        and all others become Special Features (ordered by duration descending).

        Episodes without a known episode number get sequential "Unknown Episode N"
        labels so they are never left without an organised path.

        An item that cannot be resolved keeps ``proposed_path`` None: it has no
        destination, stays where it is in its source folder and waits for a
        match. It is never renamed or moved into a holding folder.

        This reads the destination folders on the NAS. Call it from a proposal
        refresh or right before organizing, never from a read endpoint.
        """
        groups: Dict[Tuple[str, Any], List[int]] = defaultdict(list)
        source_root_groups: Dict[str, List[int]] = defaultdict(list)
        # (main_exists, next_special_num, main_duration_ms, next_version_num)
        movie_folder_state_cache: Dict[str, Tuple[bool, int, Optional[float], int]] = {}
        unknown_episode_state_cache: Dict[str, int] = {}  # cache_key -> next_unknown_N

        def _subfolder_for(media_type: str) -> str:
            return {
                "documentary": settings.folder_documentaries,
                "live_performance": settings.folder_live_performances,
            }.get(media_type, settings.folder_movies)

        def _movie_folder_state(
            best_match: Dict[str, Any],
        ) -> Tuple[bool, int, Optional[float], int]:
            """Return (main_exists, next_special_number, main_duration_ms, next_version_number)."""
            media_type = (best_match.get("media_type") or "movie").lower()
            if media_type in ("episode", "series"):
                return False, 1, None, 2

            cache_key = self._folder_title(best_match).lower()
            if cache_key not in movie_folder_state_cache:
                movie_folder_state_cache[cache_key] = self._scan_movie_folder_state(best_match)
            return movie_folder_state_cache[cache_key]

        def _unknown_episode_state(best_match: Dict[str, Any]) -> int:
            """Return the next available unknown-episode number for this series/season."""
            folder = self._folder_title(best_match)
            season = best_match.get("season")
            season_str = f"Season {int(season):02d}" if season is not None else "Season 00"
            cache_key = f"{folder.lower()}:{season_str}"
            if cache_key in unknown_episode_state_cache:
                val = unknown_episode_state_cache[cache_key]
                unknown_episode_state_cache[cache_key] = val + 1
                return val
            dest_dir = os.path.join(
                storage_paths.library_root(), settings.folder_tv_shows, folder, season_str
            )
            highest = 0
            if os.path.isdir(dest_dir):
                try:
                    for name in os.listdir(dest_dir):
                        m = re.search(r"Unknown Episode\s+(\d+)", name, re.IGNORECASE)
                        if m:
                            highest = max(highest, int(m.group(1)))
                except OSError:
                    pass
            unknown_episode_state_cache[cache_key] = highest + 2
            return highest + 1

        def _source_root_key(item: Dict[str, Any]) -> str:
            return self._source_root_for(item.get("file_path"), item.get("ingress_path"))

        def _looks_like_companion_item(item: Dict[str, Any]) -> bool:
            parsed_info = item.get("parsed_info") or {}
            best_match = item.get("best_match") or {}
            file_name = str(item.get("file_name") or "")
            parent_name = os.path.basename(os.path.dirname(str(item.get("file_path") or "")))
            stem = os.path.splitext(file_name)[0].strip()

            return (
                bool(parsed_info.get("is_companion"))
                or parsed_info.get("classification_hint") == "special_feature"
                or self.parser.is_generic_companion_label(parsed_info.get("title") or "")
                or self.parser.is_generic_companion_label(best_match.get("title") or "")
                or self.parser.is_generic_companion_label(parent_name)
                or bool(re.match(r"^[A-Za-z]\d+[_-]t\d+$", stem))
            )

        def _is_mapped_track(item: Dict[str, Any]) -> bool:
            # A disc track mapped to an episode has its own episode proposal; it
            # neither anchors nor inherits a companion match.
            mapping = (item.get("parsed_info") or {}).get("track_mapping") or {}
            return bool(mapping.get("mapped")) and mapping.get("role") == ROLE_EPISODE

        def _classification_override(item: Dict[str, Any]) -> Optional[str]:
            override = (
                item.get("classification_override")
                or (item.get("parsed_info") or {}).get("classification_override")
            )
            if not override:
                # A manual override always wins; otherwise, in assist mode, a
                # confident AI decision acts like one.
                if self.ai_classifier is not None and self.ai_classifier.drives_decisions:
                    return self.ai_classifier.confident_label(
                        (item.get("parsed_info") or {}).get("ai_classification")
                    )
                return None
            normalized = str(override).strip().lower()
            return normalized if normalized in VALID_CLASSIFICATION_OVERRIDES else None

        # Items that came in with a path: organized already, or being organized
        # right now. Their path and match are never rewritten here.
        resolved: Set[int] = set()

        for i, item in enumerate(items):
            if item.get("proposed_path"):
                # Preserve already-resolved destination paths captured from
                # successful organization operations. A matched one still
                # anchors the companion files waiting in its source folder.
                resolved.add(i)
                if isinstance(item.get("best_match"), dict) and item.get("best_match"):
                    source_root = _source_root_key(item)
                    if source_root:
                        source_root_groups[source_root].append(i)
                continue

            source_root = _source_root_key(item)
            if source_root:
                source_root_groups[source_root].append(i)

            title_key = self._proposal_title_key(item)
            if title_key is not None:
                groups[title_key].append(i)
            else:
                items[i]["proposed_path"] = None

        # Special Feature N and Version N are numbered per destination folder,
        # by one counter shared by the title-group pass and the companion pass
        # below. Each used to start from what the folder holds on disk, so two
        # files proposed in one refresh could get the same number. The counter
        # starts after the highest number on disk and after any number a final
        # item (organized, or being organized) already holds.
        def _folder_key(best_match: Dict[str, Any]) -> Tuple[str, str]:
            media_type = (best_match.get("media_type") or "movie").lower()
            return (_subfolder_for(media_type), self._folder_title(best_match).lower())

        reserved_numbers: Dict[Tuple[str, Tuple[str, str]], int] = defaultdict(int)
        for i in resolved:
            match = items[i].get("best_match")
            path = items[i].get("proposed_path")
            if not isinstance(match, dict) or not match or not path:
                continue
            if (match.get("media_type") or "movie").lower() in ("episode", "series"):
                continue
            key = _folder_key(match)
            stem = os.path.splitext(os.path.basename(str(path).replace("\\", "/")))[0]
            special_m = re.match(r"^Special Feature\s+(\d+)$", stem, re.IGNORECASE)
            version_m = re.search(r"\s+-\s+Version\s+(\d+)$", stem, re.IGNORECASE)
            if special_m:
                slot = ("special", key)
                reserved_numbers[slot] = max(reserved_numbers[slot], int(special_m.group(1)))
            elif version_m:
                slot = ("version", key)
                reserved_numbers[slot] = max(reserved_numbers[slot], int(version_m.group(1)))

        next_numbers: Dict[Tuple[str, Tuple[str, str]], int] = {}
        # index -> folder key of the Special Feature slot it was given
        special_slot_of: Dict[int, Tuple[str, str]] = {}

        def _take_number(kind: str, best_match: Dict[str, Any]) -> int:
            slot = (kind, _folder_key(best_match))
            if slot not in next_numbers:
                _, disk_special, _, disk_version = _movie_folder_state(best_match)
                disk_next = disk_special if kind == "special" else disk_version
                next_numbers[slot] = max(disk_next, reserved_numbers[slot] + 1)
            number = next_numbers[slot]
            next_numbers[slot] = number + 1
            return number

        def _propose_special(idx: int, best_match: Dict[str, Any]) -> None:
            items[idx]["proposed_path"] = self._build_special_path(
                items[idx].get("file_name") or "", best_match, _take_number("special", best_match)
            )
            special_slot_of[idx] = _folder_key(best_match)

        def _propose_version(idx: int, best_match: Dict[str, Any]) -> None:
            items[idx]["proposed_path"] = self._build_version_path(
                items[idx].get("file_name") or "", best_match, _take_number("version", best_match)
            )

        for indices in groups.values():
            sample_match = items[indices[0]].get("best_match") or {}
            media_type = (sample_match.get("media_type") or "movie").lower()

            # ── Episode handling ──────────────────────────────────────────────
            if media_type in ("episode", "series"):
                for idx in indices:
                    ep_match = dict(items[idx].get("best_match") or {})
                    parsed_info = items[idx].get("parsed_info") or {}
                    override = _classification_override(items[idx])

                    if ep_match.get("season") is None and parsed_info.get("season") is not None:
                        ep_match["season"] = parsed_info.get("season")
                    if ep_match.get("episode") is None and parsed_info.get("episode") is not None:
                        ep_match["episode"] = parsed_info.get("episode")
                    if ep_match.get("episode_title") is None and parsed_info.get("episode_title"):
                        ep_match["episode_title"] = parsed_info.get("episode_title")
                    self._carry_episode_end(ep_match, parsed_info)

                    items[idx]["best_match"] = ep_match
                    if override == "special_feature":
                        # A show's extra keeps its own name; no number is used.
                        items[idx]["proposed_path"] = self._build_special_path(
                            items[idx]["file_name"], ep_match, 1
                        )
                    elif ep_match.get("episode") is not None:
                        items[idx]["proposed_path"] = self._build_main_path(
                            items[idx]["file_name"], ep_match
                        )
                    else:
                        unknown_n = _unknown_episode_state(ep_match)
                        enriched = dict(ep_match)
                        enriched["unknown_episode_number"] = unknown_n
                        items[idx]["best_match"] = enriched
                        items[idx]["proposed_path"] = self._build_main_path(
                            items[idx]["file_name"], enriched
                        )
                continue

            # ── Movie / documentary / live_performance handling ───────────────
            main_exists, _, main_duration_ms, _ = _movie_folder_state(sample_match)
            threshold = settings.movie_version_duration_threshold

            ordered = sorted(
                indices,
                key=lambda i: items[i].get("media_duration_ms") or 0,
                reverse=True,
            )

            forced_main = [idx for idx in ordered if _classification_override(items[idx]) == "main_feature"]
            forced_special = [idx for idx in ordered if _classification_override(items[idx]) == "special_feature"]
            forced_version = [idx for idx in ordered if _classification_override(items[idx]) == "alternate_version"]

            if main_exists:
                for idx in ordered:
                    override = _classification_override(items[idx])
                    item_duration = items[idx].get("media_duration_ms") or 0
                    # When duration metadata is unavailable, prefer keeping the
                    # duplicate as an alternate version rather than collapsing it
                    # into a special feature or risking an overwrite.
                    is_version = (
                        override == "alternate_version"
                        or (
                            override != "special_feature"
                            and (
                                main_duration_ms is None
                                or item_duration <= 0
                                or item_duration >= threshold * main_duration_ms
                            )
                        )
                    )
                    if is_version:
                        _propose_version(idx, items[idx]["best_match"])
                    else:
                        _propose_special(idx, items[idx]["best_match"])
                continue

            remaining = [
                idx for idx in ordered
                if idx not in forced_special and idx not in forced_version
            ]
            main_idx = forced_main[0] if forced_main else (remaining[0] if remaining else None)

            for idx in forced_special:
                _propose_special(idx, items[idx]["best_match"])

            for idx in forced_version:
                _propose_version(idx, items[idx]["best_match"])

            if main_idx is not None:
                items[main_idx]["proposed_path"] = self._build_main_path(
                    items[main_idx]["file_name"], items[main_idx]["best_match"]
                )

            auto_others = [
                idx for idx in remaining
                if idx != main_idx
            ]
            # A second full-length cut on the same disc (theatrical + extended) is another version of the
            # film, not a bonus feature: the same runtime rule as above, measured against the chosen main.
            # On 364 library movies this took discs with several cuts from 0% to 87% fully right
            # (docs/guides/LOCAL_DECIDER.md). Unknown durations stay special, as before.
            chosen_main_ms = (items[main_idx].get("media_duration_ms") or 0) if main_idx is not None else 0
            for idx in auto_others:
                item_duration = items[idx].get("media_duration_ms") or 0
                if chosen_main_ms > 0 and item_duration > 0 and item_duration >= threshold * chosen_main_ms:
                    _propose_version(idx, items[idx]["best_match"])
                else:
                    _propose_special(idx, items[idx]["best_match"])

        # Fallback: companion files from the same source root should inherit the
        # matched movie/show anchor instead of being matched to generic titles like
        # "Extras" or "Special Features".
        for source_indices in source_root_groups.values():
            matched = [
                i
                for i in source_indices
                if items[i].get("proposed_path") and isinstance(items[i].get("best_match"), dict)
            ]
            if not matched:
                continue

            anchor_candidates = [
                i for i in matched if not _looks_like_companion_item(items[i]) and not _is_mapped_track(items[i])
            ]
            if not anchor_candidates:
                continue

            anchor_idx = max(anchor_candidates, key=lambda i: items[i].get("media_duration_ms") or 0)
            anchor_match = dict(items[anchor_idx].get("best_match") or {})
            if not anchor_match:
                continue

            # Files explicitly classified as the feature or another cut of it
            # (manually, or by the AI in assist mode) keep the path the title
            # group gave them instead of being swept into special features.
            companion_indices = [
                i for i in source_indices
                if i != anchor_idx and i not in resolved and _looks_like_companion_item(items[i])
                and not _is_mapped_track(items[i])
                and _classification_override(items[i]) not in ("main_feature", "alternate_version")
            ]

            anchor_key = _folder_key(anchor_match)
            for idx in sorted(
                companion_indices,
                key=lambda i: items[i].get("media_duration_ms") or 0,
                reverse=True,
            ):
                if special_slot_of.get(idx) == anchor_key:
                    # Already numbered in the anchor's folder by its title group.
                    continue
                inherited_match = dict(anchor_match)
                parsed_info = items[idx].get("parsed_info") or {}
                if inherited_match.get("media_type") in ("episode", "series"):
                    if parsed_info.get("season") is not None:
                        inherited_match["season"] = parsed_info.get("season")
                    else:
                        inherited_match.pop("season", None)
                    if parsed_info.get("episode") is not None:
                        inherited_match["episode"] = parsed_info.get("episode")
                    else:
                        inherited_match.pop("episode", None)
                    inherited_match.pop("episode_end", None)
                    self._carry_episode_end(inherited_match, parsed_info)
                    if parsed_info.get("episode_title"):
                        inherited_match["episode_title"] = parsed_info.get("episode_title")
                    else:
                        inherited_match.pop("episode_title", None)

                inherited_match["inferred_from_source_root"] = True
                items[idx]["best_match"] = inherited_match
                _propose_special(idx, inherited_match)

        self._name_extras_by_category(items, resolved)

    @staticmethod
    def _name_extras_by_category(items: List[Dict[str, Any]], resolved: Set[int]) -> None:
        """Give an extra with a known type its Jellyfin name: ``Title (Year)[ N]-<type>.ext``.

        Applies to items proposed as a special feature whose parsed_info carries
        ``extras_category`` (a ripped extra). The folder the proposal chose is kept; only the
        file name changes. Names are numbered per folder against what is on disk and what the
        other items in this pass were given.
        """
        from services import extras_taxonomy

        taken: Dict[str, Set[str]] = {}

        def _taken_in(directory: str) -> Set[str]:
            key = directory.lower()
            if key not in taken:
                names: Set[str] = set()
                try:
                    names = {name.lower() for name in os.listdir(PathBuilder.absolute(storage_paths.library_root(), directory))}
                except OSError:
                    pass
                taken[key] = names
            return taken[key]

        def _split(path: Any) -> Tuple[str, str]:
            directory, _, name = str(path).replace(chr(92), "/").rpartition("/")
            return directory, name

        for i in resolved:
            path = items[i].get("proposed_path")
            if path:
                directory, name = _split(path)
                _taken_in(directory).add(name.lower())

        pending = [i for i in range(len(items)) if i not in resolved]
        for idx in sorted(pending, key=lambda i: str(items[i].get("file_name") or "").lower()):
            item = items[idx]
            parsed_info = item.get("parsed_info") or {}
            category = parsed_info.get("extras_category")
            match = item.get("best_match")
            path = item.get("proposed_path")
            if category not in extras_taxonomy.CATEGORY_TO_SUFFIX or not path or not isinstance(match, dict):
                continue
            override = item.get("classification_override") or parsed_info.get("classification_override")
            if override != "special_feature":
                continue
            directory, old_name = _split(path)
            extension = os.path.splitext(old_name)[1] or os.path.splitext(str(item.get("file_name") or ""))[1]
            base = PathBuilder.folder_name(match.get("title"), match.get("year"))
            used = _taken_in(directory)
            name = extras_taxonomy.extra_file_name(base, category, extension, used)
            used.add(name.lower())
            item["proposed_path"] = f"{directory}/{name}" if directory else name

    @staticmethod
    def _extract_organized_path(assignment_result: Dict[str, Any]) -> Optional[str]:
        """Return the concrete destination path from an organization result."""
        if not assignment_result:
            return None

        org = assignment_result.get("organization_result") or {}
        operations = org.get("operations") or []
        for op in operations:
            destination = op.get("destination")
            if destination:
                return destination

        target_path = org.get("targetPath")
        if target_path:
            return target_path

        return None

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
        if IngressQueueService._is_within_path(file_path_abs, ingress_root_abs):
            rel = os.path.relpath(file_path_abs, ingress_root_abs)
            top_segment = rel.split(os.sep, 1)[0]
            if top_segment and top_segment not in (".", ".."):
                return os.path.join(ingress_root_abs, top_segment)
        return os.path.dirname(file_path_abs)

    @classmethod
    def _proposal_title_key(cls, item: Dict[str, Any]) -> Optional[Tuple[str, Any]]:
        """Key shared by the items matched to the same title and year."""
        match = item.get("best_match")
        if not isinstance(match, dict) or not match:
            return None
        parsed_info = item.get("parsed_info") or {}
        title = (
            match.get("title")
            or parsed_info.get("title")
            or os.path.basename(cls._source_root_for(item.get("file_path"), item.get("ingress_path")))
            or os.path.basename(item.get("ingress_path") or "")
            or None
        )
        if not title:
            return None
        return (str(title).lower(), match.get("year"))

    @classmethod
    def _proposal_keys(cls, item: Dict[str, Any]) -> Set[Tuple[Any, ...]]:
        """Groups an item's proposal is resolved in: its source folder and its title."""
        keys: Set[Tuple[Any, ...]] = {
            ("root", cls._source_root_for(item.get("file_path"), item.get("ingress_path")))
        }
        title_key = cls._proposal_title_key(item)
        if title_key is not None:
            keys.add(("title",) + title_key)
        return keys

    def _item_proposal_keys(self, item: IngressQueueItem) -> Set[Tuple[Any, ...]]:
        return self._proposal_keys(
            {
                "file_path": item.file_path,
                "ingress_path": item.ingress_path,
                "best_match": item.best_match,
                "parsed_info": item.parsed_info,
            }
        )

    def _proposal_scope(self, keys: Iterable[Tuple[Any, ...]]) -> List[str]:
        """Ids of every item whose proposal can depend on the given groups.

        Items are linked when they share a title or a source folder, and links
        are followed transitively. The caller holds the lock.
        """
        pending: Set[Tuple[Any, ...]] = set(keys)
        if not pending:
            return []

        keys_by_id = {
            item_id: self._item_proposal_keys(self.items_by_id[item_id])
            for item_id in self.item_order
        }
        seen: Set[Tuple[Any, ...]] = set()
        scope: Set[str] = set()
        while pending:
            seen |= pending
            reached = [
                item_id
                for item_id, own_keys in keys_by_id.items()
                if item_id not in scope and own_keys & pending
            ]
            scope.update(reached)
            pending = set()
            for item_id in reached:
                pending |= keys_by_id[item_id] - seen
        return [item_id for item_id in self.item_order if item_id in scope]

    def _proposal_is_final(self, item: IngressQueueItem) -> bool:
        """True when the stored path is where the file went (or is going right now)."""
        return item.status == QUEUE_COMPLETED or item.id in self._organizing_ids

    def _proposal_snapshot(
        self,
        item_ids: Iterable[str],
        resolving: Optional[IngressQueueItem] = None,
    ) -> List[Dict[str, Any]]:
        """Item dicts to resolve proposals on. The caller holds the lock.

        An open item has its path cleared so it is resolved again. An item whose
        path is final keeps it and is never rewritten. It is included, when it
        has a match, only so the companion files still waiting in its source
        folder can inherit that match: organizing the main feature must not
        strand its extras. ``resolving`` is the item the caller is about to
        organize; its path is resolved again like an open one. An ignored item
        is left out: it neither anchors its folder nor takes a numbered slot.
        """
        snapshot: List[Dict[str, Any]] = []
        for item_id in item_ids:
            item = self.items_by_id[item_id]
            if item.status == QUEUE_IGNORED and item is not resolving:
                continue
            entry = item.to_dict()
            if item is resolving or not self._proposal_is_final(item):
                entry["proposed_path"] = None
            elif not (entry.get("proposed_path") and isinstance(item.best_match, dict) and item.best_match):
                continue
            snapshot.append(entry)
        return snapshot

    @staticmethod
    def _role_hints(
        proposed_path: Optional[str],
        match: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Organization hints implied by a proposed path."""
        hints: Dict[str, Any] = {
            "is_alternate_version": False,
            "version_number": None,
            "special_feature_number": None,
            "unknown_episode_label": None,
        }
        if not proposed_path:
            return hints

        stem = os.path.splitext(os.path.basename(proposed_path))[0]
        media_type = ((match or {}).get("media_type") or "movie").lower()

        if media_type in ("movie", "documentary", "live_performance"):
            version_match = re.search(r"\s+-\s+Version\s+(\d+)$", stem, re.IGNORECASE)
            special_match = re.match(r"^Special Feature\s+(\d+)$", stem, re.IGNORECASE)
            if version_match:
                hints["is_alternate_version"] = True
                hints["version_number"] = int(version_match.group(1))
            elif special_match:
                hints["special_feature_number"] = int(special_match.group(1))
        elif media_type in ("episode", "series"):
            if (match or {}).get("episode") is None or re.search(
                r"Unknown Episode\s+\d+", stem, re.IGNORECASE
            ):
                hints["unknown_episode_label"] = stem
        return hints

    def _refresh_proposed_paths(
        self,
        keys: Optional[Iterable[Tuple[Any, ...]]] = None,
    ) -> List[IngressQueueItem]:
        """Recompute stored proposals; return the items whose proposed path changed.

        ``keys`` limits the work to the items grouped with whatever just
        changed; ``None`` recomputes the whole queue. This probes destination
        folders on the NAS, so async callers run it in a worker thread.
        """
        with self._proposal_refresh_lock:
            with self.lock:
                scope = list(self.item_order) if keys is None else self._proposal_scope(keys)
                snapshot = self._proposal_snapshot(scope)
            if all(entry.get("proposed_path") for entry in snapshot):
                # Nothing open to resolve (final items only, or nothing at all).
                return []

            self._enrich_proposed_paths(snapshot)

            changed: List[IngressQueueItem] = []
            with self.lock:
                for entry in snapshot:
                    item = self.items_by_id.get(entry.get("id"))
                    if item is None or self._proposal_is_final(item):
                        continue

                    proposed_path = entry.get("proposed_path") or None
                    resolved_match = entry.get("best_match")
                    if not isinstance(resolved_match, dict) or not resolved_match:
                        resolved_match = None

                    if proposed_path and resolved_match and resolved_match != item.best_match:
                        self._proposal_matches[item.id] = resolved_match
                    else:
                        self._proposal_matches.pop(item.id, None)

                    hints = self._role_hints(proposed_path, resolved_match or item.best_match)
                    for name, value in hints.items():
                        setattr(item, name, value)

                    if item.proposed_path != proposed_path:
                        item.proposed_path = proposed_path
                        changed.append(item)
            return changed

    async def _store_proposals(
        self,
        keys: Optional[Iterable[Tuple[Any, ...]]] = None,
        skip_persist: Iterable[str] = (),
    ) -> List[IngressQueueItem]:
        """Refresh proposals off the event loop and persist the rows that changed."""
        key_set = None if keys is None else set(keys)
        changed = await asyncio.to_thread(self._refresh_proposed_paths, key_set)
        skipped = set(skip_persist)
        for item in changed:
            if item.id not in skipped:
                await self._persist_queue_item(item)
        return changed

    async def _store_proposals_safely(
        self,
        keys: Optional[Iterable[Tuple[Any, ...]]] = None,
        skip_persist: Iterable[str] = (),
    ) -> List[IngressQueueItem]:
        """Like _store_proposals, but a refresh error never fails the caller.

        The proposals are a derived view; the queue transition that triggered
        the refresh must still be saved.
        """
        try:
            return await self._store_proposals(keys, skip_persist)
        except Exception as exc:
            logger.warning("Failed to refresh stored ingress proposals", error=str(exc))
            return []

    async def refresh_proposals(self, item_ids: Optional[Iterable[str]] = None) -> int:
        """Recompute stored proposals for the given items and everything grouped
        with them (the whole queue when omitted). Returns how many changed."""
        keys: Optional[Set[Tuple[Any, ...]]] = None
        if item_ids is not None:
            keys = set()
            with self.lock:
                for item_id in item_ids:
                    item = self.items_by_id.get(item_id)
                    if item is not None:
                        keys |= self._item_proposal_keys(item)
        changed = await self._store_proposals_safely(keys)
        return len(changed)

    def _item_view(self, item: IngressQueueItem) -> Dict[str, Any]:
        """Item as the API returns it: the stored proposal together with the
        match it was resolved with."""
        view = item.to_dict()
        resolved_match = self._proposal_matches.get(item.id)
        if resolved_match:
            view["best_match"] = dict(resolved_match)
        return view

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

    async def process_pending_items(self, max_items: int = 25) -> List[Dict[str, Any]]:
        """Process up to max_items pending queue items."""
        processed_items: List[Dict[str, Any]] = []

        limit = max(1, min(max_items, 500))
        for _ in range(limit):
            processed = await self.process_next_item()
            if processed is None:
                break
            processed_items.append(self._item_view(processed))

        return processed_items

    def _get_next_pending_item(self) -> Optional[IngressQueueItem]:
        pending_items = [
            self.items_by_id[item_id]
            for item_id in self.item_order
            if self.items_by_id[item_id].status == QUEUE_PENDING and item_id not in self._claimed_ids
        ]

        if not pending_items:
            return None

        pending_items.sort(key=lambda item: (-item.priority, item.queued_at))
        return pending_items[0]

    def _calculate_confidence(self, parsed_info: Dict[str, Any]) -> int:
        media_type = parsed_info.get("media_type")
        title = parsed_info.get("title") or ""

        score = 0
        if title:
            score += 35

        if media_type == "movie":
            score += 20
            if parsed_info.get("year") is not None:
                score += 25
        elif media_type == "episode":
            score += 25
            if parsed_info.get("season") is not None:
                score += 10
            if parsed_info.get("episode") is not None:
                score += 10

        if parsed_info.get("quality"):
            score += 5

        return max(0, min(score, 100))

    # ------------------------------------------------------------------
    # Disc track sets (MakeMKV B1_t00.mkv files of a TV disc)
    # ------------------------------------------------------------------

    _TRACK_SET_CACHE_MAX = 256
    _NON_YEAR_PAREN_GROUP = re.compile(r"\((?!\s*(?:19|20)\d{2})[^)]*\)")

    def _track_set_queries(
        self, file_path: str, ingress_path: str, parsed_info: Dict[str, Any]
    ) -> List[Tuple[str, Optional[int]]]:
        """Series titles to try for a track set, most specific first.

        "SpongeBob SquarePants (lost at sea) (1999-)" is tried as is, then
        without the volume name in parentheses, then as its parent folder.
        """
        folder = os.path.dirname(os.path.abspath(file_path))
        folder_name = os.path.basename(folder)
        year = self.parser._folder_year(folder_name) or parsed_info.get("year")
        names = [folder_name, self._NON_YEAR_PAREN_GROUP.sub(" ", folder_name)]
        parent = os.path.dirname(folder)
        root = os.path.abspath(ingress_path) if ingress_path else ""
        if root and parent != root and self._is_within_path(parent, root):
            names.append(os.path.basename(parent))
        queries: List[Tuple[str, Optional[int]]] = []
        seen: Set[str] = set()
        for name in names:
            title = self.parser._clean_folder_title(name)
            key = self.parser.normalize_title(title)
            if not key or key in seen or self.parser.is_generic_companion_label(title):
                continue
            if key in self.parser._generic_root_folders:
                continue
            seen.add(key)
            queries.append((title, self.parser._folder_year(name) or year))
        return queries

    def _track_set_files(self, candidate: IngressQueueItem) -> List[TrackFile]:
        """Every MakeMKV track file in the candidate's folder, with the durations known so far."""
        folder = os.path.dirname(os.path.abspath(candidate.file_path))
        paths: List[str] = []
        try:
            for name in os.listdir(folder):
                full_path = os.path.join(folder, name)
                if (
                    is_track_stem(os.path.splitext(name)[0])
                    and self._is_video_file_path(full_path)
                    and os.path.isfile(full_path)
                ):
                    paths.append(os.path.abspath(full_path))
        except OSError:
            paths = []
        with self.lock:
            queued = {
                os.path.abspath(item.file_path): item
                for item in self.items_by_id.values()
                if os.path.dirname(os.path.abspath(item.file_path)) == folder
                and is_track_stem(os.path.splitext(item.file_name)[0])
            }
        if not paths:
            paths = list(queued)
        own_path = os.path.abspath(candidate.file_path)
        if own_path not in paths:
            paths.append(own_path)

        tracks: List[TrackFile] = []
        for path in paths:
            item = candidate if path == own_path else queued.get(path)
            duration = item.media_duration_ms if item is not None else None
            if duration is None:
                duration = _get_file_duration(path)
                if item is not None and duration is not None:
                    with self.lock:
                        if item.media_duration_ms is None:
                            item.media_duration_ms = duration
            tracks.append(TrackFile(
                file_path=path,
                stem=os.path.splitext(os.path.basename(path))[0],
                duration_ms=duration,
            ))
        return tracks

    def _match_track_set(
        self, candidate: IngressQueueItem, parsed_info: Dict[str, Any]
    ) -> Optional[Tuple[Dict[str, Any], Dict[str, Any], str]]:
        """Match result, track_mapping info and review reason for a disc track file.

        None when the file is not a MakeMKV track of a TV set; the caller then
        runs the normal matcher.
        """
        matcher = self.auto_matcher_service
        if not isinstance(matcher, AutoMatcherService):
            return None
        if not is_track_stem(os.path.splitext(candidate.file_name)[0]):
            return None
        if parsed_info.get("imdb_id") or parsed_info.get("tmdb_id"):
            return None  # the id-first lookup settles identity
        mapper = DiscTrackMapper(matcher)
        if not mapper.available():
            return None

        tracks = self._track_set_files(candidate)
        folder = os.path.dirname(os.path.abspath(candidate.file_path))
        key = (folder, tuple(sorted((t.stem, t.duration_ms) for t in tracks)))
        if key in self._track_set_cache:
            mapping = self._track_set_cache[key]
        else:
            try:
                mapping = mapper.map_set(
                    os.path.basename(folder),
                    self._track_set_queries(candidate.file_path, candidate.ingress_path, parsed_info),
                    tracks,
                )
            except Exception as exc:
                logger.warning("Disc track mapping failed", folder=folder, error=str(exc))
                return None
            if len(self._track_set_cache) >= self._TRACK_SET_CACHE_MAX:
                self._track_set_cache.clear()
            self._track_set_cache[key] = mapping
        if mapping is None:
            return None

        own = mapping.files.get(os.path.abspath(candidate.file_path)) or {}
        series = dict(mapping.series)
        breakdown = list(series.get("score_breakdown") or []) + [dict(e) for e in mapping.set_entries]
        file_note = own.get("note")
        info: Dict[str, Any] = {
            "mapped": mapping.mapped,
            "role": own.get("role"),
            "set_folder": os.path.basename(folder),
            "set_size": len(tracks),
            "series_title": series.get("title"),
            "series_tmdb_id": series.get("media_id"),
        }
        reason = mapping.review_reason + (f"; this file: {file_note}" if file_note else "")

        if mapping.mapped and own.get("role") == ROLE_EPISODE:
            breakdown.append({"rule": "track_episode", "points": 0, "note": file_note})
            runtime_entry = matcher._runtime_entry(
                candidate.media_duration_ms,
                int(round(own["runtime"])) if own.get("runtime") else None,
                episode=True,
            )
            if runtime_entry is not None:
                breakdown.append(runtime_entry)
            breakdown.append({
                "rule": "needs_confirmation",
                "points": 0,
                "note": "episode guessed from track order and durations; never auto-assigned",
            })
            best = dict(series)
            best.update({
                "season": own["season"],
                "episode": own["episode"],
                "episode_title": own.get("episode_title"),
                "score_breakdown": breakdown,
                "confidence_score": max(0, min(sum(int(e.get("points") or 0) for e in breakdown), 100)),
            })
            best["match_reason"] = matcher._format_reason(breakdown)
            info.update({"season": own["season"], "episode": own["episode"]})
            return (
                {"status": "success", "found": True, "candidates": [best], "best_match": best,
                 "ambiguous": False, "margin": None, "lookup": "track_set"},
                info,
                reason,
            )

        # Unmapped set, or a non-episode track of a mapped set: the series is
        # shown as a candidate but nothing is proposed.
        if file_note:
            breakdown.append({"rule": "track_role", "points": 0, "note": file_note})
        series["score_breakdown"] = breakdown
        series["match_reason"] = matcher._format_reason(breakdown)
        return (
            {"status": "success", "found": False, "candidates": [series], "best_match": None,
             "ambiguous": False, "margin": None, "lookup": "track_set"},
            info,
            reason,
        )

    def _run_matcher(self, parsed_info: Dict[str, Any]) -> Dict[str, Any]:
        if self.auto_matcher_service is None:
            return {"status": "matcher_unavailable", "candidates": [], "best_match": None}

        try:
            return self.auto_matcher_service.search_and_match(parsed_info)
        except Exception as exc:
            logger.error("Auto-matcher failed", error=str(exc))
            return {"status": "matcher_failed", "candidates": [], "best_match": None}

    def _apply_resolved_path_hints(
        self,
        item: IngressQueueItem,
        resolved_item: Dict[str, Any],
    ) -> None:
        """Apply a freshly resolved proposal and its organization hints to the live queue item."""
        item.proposed_path = resolved_item.get("proposed_path") or None

        resolved_match = resolved_item.get("best_match")
        if isinstance(resolved_match, dict) and resolved_match:
            item.best_match = resolved_match
        # The live match now is the resolved one.
        self._proposal_matches.pop(item.id, None)

        media_type = ((item.best_match or {}).get("media_type") or "movie").lower()
        if item.proposed_path and media_type in ("episode", "series"):
            parsed_info = item.parsed_info or {}
            for field in ("season", "episode"):
                if (item.best_match or {}).get(field) is None and parsed_info.get(field) is not None:
                    item.best_match = dict(item.best_match or {})
                    item.best_match[field] = parsed_info.get(field)
            if (item.best_match or {}).get("episode_end") is None and parsed_info.get("episode_end") is not None:
                carried = dict(item.best_match or {})
                self._carry_episode_end(carried, parsed_info)
                item.best_match = carried

        for name, value in self._role_hints(item.proposed_path, item.best_match).items():
            setattr(item, name, value)

    def _prime_organization_hints_for_item(self, item: IngressQueueItem) -> None:
        """Resolve the item's destination and role from current disk state, right
        before it is organized.

        The stored proposal can be stale by then (files added or removed on the
        NAS since the last refresh), so the item's whole group is resolved again
        instead of trusting it. An item without a match of its own still gets
        one here when it is a companion file of a matched item in its folder,
        including one that was organized earlier.
        """
        if item.media_duration_ms is None:
            item.media_duration_ms = _get_file_duration(item.file_path)

        with self.lock:
            snapshot = self._proposal_snapshot(
                self._proposal_scope(self._item_proposal_keys(item)),
                resolving=item,
            )
        if all(entry.get("id") != item.id for entry in snapshot):
            own_entry = item.to_dict()
            own_entry["proposed_path"] = None
            snapshot.append(own_entry)

        self._enrich_proposed_paths(snapshot)

        resolved_item = next((entry for entry in snapshot if entry.get("id") == item.id), None)
        if resolved_item is not None:
            self._apply_resolved_path_hints(item, resolved_item)
        self._make_plan_unique(item)

    @staticmethod
    def _make_plan_unique(item: IngressQueueItem) -> None:
        """Settle a name collision in the plan, not at move time.

        The numbering above already steps past Special Feature and Version
        files on disk; this covers any other file sitting at the planned path
        (an episode organized before, a hand-placed file). The proposal then
        names the free path the organizer will use.
        """
        proposed = item.proposed_path
        if not proposed or os.path.isabs(proposed):
            return
        library_root = storage_paths.library_root()
        absolute = PathBuilder.absolute(library_root, proposed)
        if not os.path.exists(absolute):
            return
        if os.path.abspath(absolute) == os.path.abspath(item.file_path):
            return
        unique = PathBuilder.unique_path(absolute, item.file_path)
        prefix = f"{library_root.rstrip('/').rstrip(os.sep)}/"
        item.proposed_path = unique[len(prefix):] if unique.startswith(prefix) else unique

    async def _attempt_auto_assignment(
        self,
        item: IngressQueueItem,
        force_organize: bool = False,
        manual_action: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """Create the assignment for ``item`` (and organize it when asked).

        ``manual_action`` is True only when a person approved this item through
        an API route (manual assign, accept); the orchestrator records it as
        ``is_manual_assignment``. Automatic approvals leave it False.
        """
        # Until this returns the item's proposal belongs to this call: a refresh
        # running in a worker thread must not rewrite it between resolving the
        # destination and organizing the file.
        self._organizing_ids.add(item.id)
        try:
            # Both read the NAS (the item's folder, the destination folder, MediaInfo): off the loop.
            await asyncio.to_thread(self._repair_missing_source_path, item)
            await asyncio.to_thread(self._prime_organization_hints_for_item, item)
            queue_payload = item.to_dict()
            queue_payload["manual_assignment"] = bool(manual_action)
            return await self.assignment_orchestrator.auto_assign(
                queue_payload,
                force_organize=force_organize,
            )
        except Exception as exc:
            logger.error(
                "Auto-assignment failed",
                item_id=item.id,
                file_path=item.file_path,
                error=str(exc),
            )
            return None
        finally:
            self._organizing_ids.discard(item.id)

    @staticmethod
    def _to_timestamp(value: Any) -> Optional[float]:
        if value is None:
            return None
        if isinstance(value, (int, float)):
            return float(value)
        try:
            return value.timestamp()
        except Exception:
            return None

    async def restore_from_db(self) -> int:
        """Reload unfinished queue items from Postgres into memory.

        The queue used to live only in memory and was written to the database as a
        log, so every restart emptied the review queue and every re-scan inserted a
        new row per file. Restoring on startup (newest row per path wins, files that
        no longer exist are skipped) makes the database the source of truth.

        ``load_persisted_paths`` indexes every row, completed ones included, so a
        re-detected file finds its row. This loads the unfinished rows themselves:
        proposals and source-folder cleanup look at the whole group in memory, so
        the items of a group cannot be hydrated one at a time on demand. Ignored
        rows are restored too, so an ignored file keeps holding its folder in
        place after a restart exactly as it does before one.
        """
        if self.db_session_factory is None:
            return 0

        try:
            async with self.db_session_factory() as session:
                result = await session.execute(
                    select(DBIngressQueueItem)
                    .where(DBIngressQueueItem.status != QUEUE_COMPLETED)
                    .order_by(DBIngressQueueItem.queued_at.desc(), DBIngressQueueItem.created_at.desc())
                )
                rows = list(result.scalars().all())
        except Exception as exc:
            logger.warning("Failed to load ingress queue from database", error=str(exc))
            return 0

        restored = 0
        skipped_missing = 0
        skipped_duplicate = 0
        with self.lock:
            for row in rows:
                file_path = row.file_path
                if not file_path:
                    continue
                if file_path in self.path_to_item_id:
                    skipped_duplicate += 1
                    continue
                if not os.path.isfile(file_path):
                    skipped_missing += 1
                    continue

                parsed_info = dict(row.parsed_info or {})
                status = row.status or QUEUE_PENDING
                if status == QUEUE_PROCESSING:
                    status = QUEUE_PENDING  # interrupted mid-run; process again

                item = IngressQueueItem(
                    id=row.id,
                    file_path=file_path,
                    file_name=row.file_name or os.path.basename(file_path),
                    ingress_path=row.ingress_path or self._infer_ingress_root(file_path),
                    file_size=int(row.file_size or 0),
                    detected_at=self._to_timestamp(row.detected_at) or time.time(),
                    queued_at=self._to_timestamp(row.queued_at) or time.time(),
                    status=status,
                    priority=int(row.priority or 5),
                    attempts=int(row.attempts or 0),
                    last_attempt=self._to_timestamp(row.last_attempt),
                    processed_at=self._to_timestamp(row.processed_at),
                    last_error=row.last_error,
                    confidence_score=row.confidence_score,
                    assignment_id=row.assignment_id,
                    parsed_info=parsed_info,
                    best_match=dict(row.best_match or {}) or None,
                    match_candidates=list(row.match_candidates or []),
                    media_duration_ms=float(row.media_duration_ms) if row.media_duration_ms is not None else None,
                    proposed_path=row.proposed_path,
                    classification_override=parsed_info.get("classification_override"),
                )
                self.items_by_id[item.id] = item
                self.path_to_item_id[file_path] = item.id
                self.item_order.append(item.id)
                restored += 1

        anchors = await self._restore_completed_anchors()

        logger.info(
            "Ingress queue restored from database",
            restored=restored,
            completed_anchors=anchors,
            skipped_missing_files=skipped_missing,
            skipped_duplicate_rows=skipped_duplicate,
        )
        return restored

    async def _restore_completed_anchors(self) -> int:
        """Reload the organized items that still anchor files waiting in their folder.

        While the process runs, an organized movie stays in memory and the
        unmatched extras left in its source folder inherit its match (see
        ``_proposal_snapshot``). Completed rows were not restored, so after a
        restart those extras lost the inherited proposal. This loads, read
        only, each completed row with a match and a destination whose source
        folder holds at least one restored open item. Its file has been moved,
        so the file not existing at ``file_path`` is expected.
        """
        if self.db_session_factory is None:
            return 0

        with self.lock:
            open_roots = {
                self._source_root_for(item.file_path, item.ingress_path)
                for item in self.items_by_id.values()
                if item.status != QUEUE_COMPLETED
            }
        if not open_roots:
            return 0

        try:
            async with self.db_session_factory() as session:
                # Paths first, so only the rows that anchor something are read in full.
                keys = (
                    await session.execute(
                        select(
                            DBIngressQueueItem.id,
                            DBIngressQueueItem.file_path,
                            DBIngressQueueItem.ingress_path,
                        )
                        .where(
                            DBIngressQueueItem.status == QUEUE_COMPLETED,
                            DBIngressQueueItem.proposed_path.isnot(None),
                        )
                        .order_by(DBIngressQueueItem.queued_at.desc(), DBIngressQueueItem.created_at.desc())
                    )
                ).all()
                wanted: List[str] = []
                seen_paths: Set[str] = set()
                for row_id, file_path, ingress_path in keys:
                    if not file_path or file_path in seen_paths:
                        continue
                    seen_paths.add(file_path)
                    root = self._source_root_for(
                        file_path, ingress_path or self._infer_ingress_root(file_path)
                    )
                    if root in open_roots:
                        wanted.append(str(row_id))
                if not wanted:
                    return 0
                rows = list(
                    (
                        await session.execute(
                            select(DBIngressQueueItem).where(DBIngressQueueItem.id.in_(wanted))
                        )
                    ).scalars().all()
                )
        except Exception as exc:
            logger.warning("Failed to load completed ingress anchors", error=str(exc))
            return 0

        restored = 0
        with self.lock:
            for row in rows:
                if not row.best_match or not row.proposed_path:
                    continue
                if row.id in self.items_by_id or row.file_path in self.path_to_item_id:
                    continue
                payload = queue_item_from_row(row)
                if payload is None:
                    continue
                if not payload.get("ingress_path"):
                    payload["ingress_path"] = self._infer_ingress_root(payload["file_path"])
                item = IngressQueueItem(
                    **{key: value for key, value in payload.items() if key in QUEUE_ITEM_FIELDS}
                )
                self.items_by_id[item.id] = item
                self.path_to_item_id[item.file_path] = item.id
                self.item_order.append(item.id)
                restored += 1
        return restored

    # Statuses a row can be closed from once its file turns out to be in the library already.
    # `failed` is left alone: it records a reviewer's dismissal or an error worth keeping.
    MOVED_CLOSE_STATUSES = (QUEUE_PENDING, QUEUE_NEEDS_REVIEW, QUEUE_AUTO_ASSIGNED)
    # Below this a size match says little; such files are left for a person.
    MOVED_MIN_SIZE_BYTES = 1024 * 1024

    @staticmethod
    def _library_files_by_size(library_root: str, wanted_sizes: Set[int]) -> Dict[int, List[str]]:
        """Walk the library once and return size -> paths for the wanted sizes only."""
        found: Dict[int, List[str]] = {}
        for root, _dirs, files in os.walk(library_root):
            for name in files:
                full_path = os.path.join(root, name)
                try:
                    size = os.path.getsize(full_path)
                except OSError:
                    continue
                if size in wanted_sizes:
                    found.setdefault(size, []).append(full_path)
        return found

    async def close_moved_items(self, dry_run: bool = False) -> Dict[str, Any]:
        """Close open rows whose file left the ingest folder and is already in the library.

        A file moved into the library outside the queue (by hand, by another tool, by an
        older version) leaves its row open forever: startup skips it because the file is
        gone, but the review listing reads the table and keeps showing it. A row is closed
        (status ``ignored``, with the library path recorded) only when all of these hold:

        - its file is missing while its ingest root is present and not empty, so an
          unmounted share closes nothing;
        - the library holds a file of exactly the same size and extension.

        Rows with no such library file stay open: the file may have been deleted or lost,
        and that is for a person to decide.
        """
        summary: Dict[str, Any] = {
            "dry_run": dry_run, "checked": 0, "missing": 0, "closed": 0, "unmatched": 0, "items": [],
        }
        if self.db_session_factory is None:
            return summary
        library_root = storage_paths.library_root()
        if not library_root or not os.path.isdir(library_root):
            summary["skipped_reason"] = "library root is not available"
            return summary

        async with self.db_session_factory() as session:
            result = await session.execute(
                select(DBIngressQueueItem).where(DBIngressQueueItem.status.in_(self.MOVED_CLOSE_STATUSES))
            )
            rows = list(result.scalars().all())
        summary["checked"] = len(rows)

        root_ok: Dict[str, bool] = {}

        def _root_available(root: str) -> bool:
            if root not in root_ok:
                try:
                    root_ok[root] = os.path.isdir(root) and bool(os.listdir(root))
                except OSError:
                    root_ok[root] = False
            return root_ok[root]

        with self.lock:
            busy = {
                item_id for item_id, item in self.items_by_id.items() if item.status == QUEUE_PROCESSING
            } | set(self._organizing_ids) | set(self._claimed_ids)

        candidates = []
        for row in rows:
            file_path = row.file_path
            if not file_path or str(row.id) in busy or row.status not in self.MOVED_CLOSE_STATUSES:
                continue
            ingress_root = row.ingress_path or self._infer_ingress_root(file_path)
            if not _root_available(ingress_root) or os.path.exists(file_path):
                continue
            candidates.append(row)
        summary["missing"] = len(candidates)
        if not candidates:
            return summary

        wanted = {
            int(row.file_size) for row in candidates if int(row.file_size or 0) >= self.MOVED_MIN_SIZE_BYTES
        }
        by_size = await asyncio.to_thread(self._library_files_by_size, library_root, wanted) if wanted else {}

        for row in candidates:
            extension = os.path.splitext(file_path := str(row.file_path))[1].lower()
            library_path = next(
                (
                    path for path in by_size.get(int(row.file_size or 0), [])
                    if os.path.splitext(path)[1].lower() == extension
                ),
                None,
            )
            if library_path is None:
                summary["unmatched"] += 1
                continue
            summary["closed"] += 1
            if len(summary["items"]) < 200:
                summary["items"].append({"id": str(row.id), "file_path": file_path, "library_path": library_path})
            if not dry_run:
                await self._close_moved_row(row, library_path)

        logger.info(
            "Ingress rows for files already in the library closed",
            dry_run=dry_run,
            checked=summary["checked"],
            missing=summary["missing"],
            closed=summary["closed"],
            unmatched=summary["unmatched"],
        )
        return summary

    # ------------------------------------------------------------------
    # Files that left the ingest folder
    # ------------------------------------------------------------------

    # Rows the sweep looks at: everything a person can still see in the Inbox.
    MISSING_SWEEP_STATUSES = (
        QUEUE_PENDING, QUEUE_NEEDS_REVIEW, QUEUE_AUTO_ASSIGNED, QUEUE_FAILED, QUEUE_DISMISSED,
    )
    # Rows the sweep stamps without reporting them: an ignored file that is gone has
    # nothing to put back, so the Activity page leaves it out.
    MISSING_TRACKED_STATUSES = MISSING_SWEEP_STATUSES + (QUEUE_IGNORED,)
    MISSING_CLEARED_NOTE = "File is no longer in the ingest folder"

    def _forget_item(self, item_id: str) -> None:
        """Drop an item from memory (lock held). Its row stays in the table."""
        item = self.items_by_id.pop(item_id, None)
        if item is not None and self.path_to_item_id.get(item.file_path) == item_id:
            self.path_to_item_id.pop(item.file_path, None)
        self.item_order = [i for i in self.item_order if i != item_id]
        self._proposal_matches.pop(item_id, None)

    async def sweep_missing_files(self) -> Dict[str, Any]:
        """Record which open rows no longer have a file in the ingest folder.

        The watcher only sees files arrive, so a file deleted or moved by hand left
        its row in the Inbox for good. For every open row this stamps
        ``file_missing_since`` when the file is gone (and its ingest root is present
        and not empty, so an unmounted share marks nothing), clears the stamp when
        the file is back, and drops gone files from the in-memory queue. Nothing is
        closed here: a person clears the gone rows, or ``close_moved_items`` closes
        the ones that are already in the library.
        """
        summary: Dict[str, Any] = {"checked": 0, "marked": 0, "restored": 0, "missing": 0}
        if self.db_session_factory is None:
            return summary

        async with self.db_session_factory() as session:
            result = await session.execute(
                select(
                    DBIngressQueueItem.id,
                    DBIngressQueueItem.file_path,
                    DBIngressQueueItem.ingress_path,
                    DBIngressQueueItem.file_missing_since,
                    DBIngressQueueItem.status,
                ).where(DBIngressQueueItem.status.in_(self.MISSING_TRACKED_STATUSES))
            )
            every_row = list(result.all())
        # The numbers reported are about open rows only; ignored rows are stamped quietly.
        open_ids = {str(row[0]) for row in every_row if row[4] != QUEUE_IGNORED}
        rows = [row[:4] for row in every_row]
        summary["checked"] = len(open_ids)

        with self.lock:
            busy = {
                item_id for item_id, item in self.items_by_id.items() if item.status == QUEUE_PROCESSING
            } | set(self._organizing_ids) | set(self._claimed_ids)

        def _probe() -> Tuple[List[str], List[str]]:
            root_ok: Dict[str, bool] = {}
            gone: List[str] = []
            back: List[str] = []
            for row_id, file_path, ingress_path, missing_since in rows:
                if not file_path or str(row_id) in busy:
                    continue
                root = ingress_path or self._infer_ingress_root(file_path)
                if root not in root_ok:
                    try:
                        root_ok[root] = os.path.isdir(root) and bool(os.listdir(root))
                    except OSError:
                        root_ok[root] = False
                if not root_ok[root]:
                    continue
                exists = os.path.exists(file_path)
                if not exists and missing_since is None:
                    gone.append(str(row_id))
                elif exists and missing_since is not None:
                    back.append(str(row_id))
            return gone, back

        gone, back = await asyncio.to_thread(_probe)
        if gone or back:
            now = datetime.now(timezone.utc)
            async with self.db_session_factory() as session:
                for start in range(0, len(gone), 500):
                    await session.execute(
                        update(DBIngressQueueItem)
                        .where(DBIngressQueueItem.id.in_(gone[start:start + 500]))
                        .values(file_missing_since=now)
                    )
                for start in range(0, len(back), 500):
                    await session.execute(
                        update(DBIngressQueueItem)
                        .where(DBIngressQueueItem.id.in_(back[start:start + 500]))
                        .values(file_missing_since=None)
                    )
                await session.commit()
        if gone:
            with self.lock:
                for item_id in gone:
                    tracked = self.items_by_id.get(item_id)
                    if (
                        tracked is not None
                        and tracked.status != QUEUE_PROCESSING
                        and item_id not in self._claimed_ids
                    ):
                        self._forget_item(item_id)
        open_gone = [row_id for row_id in gone if row_id in open_ids]
        open_back = [row_id for row_id in back if row_id in open_ids]
        summary["marked"] = len(open_gone)
        summary["restored"] = len(open_back)
        summary["missing"] = (
            sum(1 for row in rows if row[3] is not None and str(row[0]) in open_ids)
            + len(open_gone) - len(open_back)
        )
        if gone or back:
            logger.info("Ingress rows checked against the ingest folder", **summary)
        return summary

    async def list_missing_items(self, limit: int = 500) -> Dict[str, Any]:
        """Open rows whose file is gone, longest-gone first, with the total count."""
        if self.db_session_factory is None:
            return {"total": 0, "items": []}
        async with self.db_session_factory() as session:
            rows = list((await session.execute(
                select(DBIngressQueueItem)
                .where(
                    DBIngressQueueItem.file_missing_since.is_not(None),
                    DBIngressQueueItem.status.in_(self.MISSING_SWEEP_STATUSES),
                )
                .order_by(DBIngressQueueItem.file_missing_since, DBIngressQueueItem.file_path)
            )).scalars().all())
        items = [
            {
                "id": str(row.id),
                "file_path": row.file_path,
                "file_name": row.file_name,
                "status": row.status,
                "missing_since": row.file_missing_since.isoformat() if row.file_missing_since else None,
            }
            for row in rows[:max(0, limit)]
        ]
        return {"total": len(rows), "items": items}

    async def clear_missing_items(self) -> Dict[str, Any]:
        """Close every open row whose file is gone (status ``ignored``). No file is touched.

        The disk is checked once more first, so a file that came back since the last
        sweep keeps its row.
        """
        if self.db_session_factory is None:
            return {"cleared": 0}
        await self.sweep_missing_files()
        async with self.db_session_factory() as session:
            rows = list((await session.execute(
                select(DBIngressQueueItem.id, DBIngressQueueItem.file_path).where(
                    DBIngressQueueItem.file_missing_since.is_not(None),
                    DBIngressQueueItem.status.in_(self.MISSING_SWEEP_STATUSES),
                )
            )).all())
            ids = [str(row[0]) for row in rows]
            now = datetime.now(timezone.utc)
            for start in range(0, len(ids), 500):
                await session.execute(
                    update(DBIngressQueueItem)
                    .where(DBIngressQueueItem.id.in_(ids[start:start + 500]))
                    .values(
                        status=QUEUE_IGNORED,
                        last_error=self.MISSING_CLEARED_NOTE,
                        proposed_path=None,
                        processed_at=now,
                        file_missing_since=None,
                    )
                )
            await session.commit()
        with self.lock:
            for row_id, file_path in rows:
                self._forget_item(str(row_id))
                self.persisted_paths[file_path] = (str(row_id), PATH_INDEX_GONE)
        logger.info("Ingress rows for missing files cleared", cleared=len(ids))
        return {"cleared": len(ids)}

    async def _close_moved_row(self, row: Any, library_path: str) -> None:
        history_extra = {"source": "moved_to_library", "library_path": library_path}
        note = {"closed_reason": "moved_to_library", "library_path": library_path}
        with self.lock:
            tracked = self.items_by_id.get(str(row.id))
            if tracked is not None:
                tracked.parsed_info = {**(tracked.parsed_info or {}), **note}
        if tracked is not None:
            try:
                await self.mark_ignored(tracked.id, history_extra=history_extra)
            except QueueItemBusy:
                pass  # picked up for processing meanwhile; the next run sees it again
            return

        # Not in memory (startup skipped it): close the row without loading it into the queue,
        # where an ignored item would hold its source folder in place.
        payload = queue_item_from_row(row)
        if payload is None:
            return
        item = IngressQueueItem(**{key: value for key, value in payload.items() if key in QUEUE_ITEM_FIELDS})
        item.parsed_info = {**(item.parsed_info or {}), **note}
        item.status = QUEUE_IGNORED
        item.processed_at = time.time()
        item.proposed_path = None
        await self._persist_queue_item(item)
        await self._record_history_event(item, "item_ignored", history_extra)

    def _queue_row_payload(self, item: IngressQueueItem) -> Dict[str, Any]:
        parsed_info = dict(item.parsed_info or {})
        if item.classification_override:
            parsed_info["classification_override"] = item.classification_override
        else:
            parsed_info.pop("classification_override", None)

        return {
            "id": item.id,
            "file_path": item.file_path,
            "file_name": item.file_name,
            "ingress_path": item.ingress_path,
            "file_size": item.file_size,
            "detected_at": self._to_datetime(item.detected_at),
            "queued_at": self._to_datetime(item.queued_at),
            "status": item.status,
            "priority": item.priority,
            "attempts": item.attempts,
            "last_attempt": self._to_datetime(item.last_attempt),
            "processed_at": self._to_datetime(item.processed_at),
            "last_error": item.last_error,
            "confidence_score": item.confidence_score,
            "assignment_id": item.assignment_id,
            "parsed_info": parsed_info,
            "best_match": dict(item.best_match or {}),
            "match_candidates": list(item.match_candidates or []),
            "media_duration_ms": item.media_duration_ms,
            "proposed_path": item.proposed_path,
        }

    def _write_queue_row(self, session: Any, existing: Any, item: IngressQueueItem) -> None:
        payload = self._queue_row_payload(item)
        if existing is None:
            session.add(DBIngressQueueItem(**payload))
        else:
            for key, value in payload.items():
                setattr(existing, key, value)

    def _adopt_row_id(self, item: IngressQueueItem, row_id: str) -> None:
        """Re-key an in-memory item to the persisted row that already tracks its file."""
        with self.lock:
            old_id = item.id
            if old_id == row_id:
                return
            self.items_by_id.pop(old_id, None)
            item.id = row_id
            self.items_by_id[row_id] = item
            self.path_to_item_id[item.file_path] = row_id
            self.item_order = [row_id if i == old_id else i for i in self.item_order]
            if old_id in self._proposal_matches:
                self._proposal_matches[row_id] = self._proposal_matches.pop(old_id)
            if old_id in self._organizing_ids:
                self._organizing_ids.discard(old_id)
                self._organizing_ids.add(row_id)
            if old_id in self._claimed_ids:
                self._claimed_ids.discard(old_id)
                self._claimed_ids.add(row_id)

    # A row write is tried this many times, with these pauses between tries. A failure after a file
    # was moved would otherwise leave the row open at a path that no longer exists.
    PERSIST_ATTEMPTS = 3
    PERSIST_RETRY_DELAYS_SECONDS = (0.25, 1.0)
    # ingest_operations row recorded when a filed item's queue row could not be written (D6).
    OP_QUEUE_ROW_UNSAVED = "queue_row_unsaved"

    async def _write_queue_item_once(self, item: IngressQueueItem) -> None:
        async with self.db_session_factory() as session:
            existing = await session.get(DBIngressQueueItem, item.id)
            try:
                self._write_queue_row(session, existing, item)
                await session.commit()
            except IntegrityError:
                # file_path is unique. The path index normally hands a re-detected file the
                # id of its row; when it could not (index not loaded, row written elsewhere)
                # the insert collides. Adopt the row that tracks this file instead of failing.
                await session.rollback()
                if existing is not None:
                    raise
                by_path = await session.execute(
                    select(DBIngressQueueItem).where(DBIngressQueueItem.file_path == item.file_path)
                )
                existing = by_path.scalar_one_or_none()
                if existing is None:
                    raise
                self._adopt_row_id(item, str(existing.id))
                self._write_queue_row(session, existing, item)
                await session.commit()
        self.persisted_paths[item.file_path] = (item.id, item.status)

    async def _persist_queue_item(
        self, item: IngressQueueItem, attempts: Optional[int] = None, record_failure: bool = True
    ) -> bool:
        """Write the item's row; True when it was saved.

        Retried a few times. When every try fails the item stays as it is in memory (the live
        queue keeps working from it), is listed in ``_unsaved_item_ids`` for
        ``flush_unsaved_items`` to try again, the failure is logged as an error and, for an item
        that was already filed, recorded in ``ingest_operations`` so the mismatch can be found
        (and ``reconcile_filed_rows`` repairs the row on the next start).
        """
        if self.db_session_factory is None:
            return True
        tries = max(1, attempts if attempts is not None else self.PERSIST_ATTEMPTS)
        last_error: Optional[BaseException] = None
        for attempt in range(tries):
            try:
                await self._write_queue_item_once(item)
            except Exception as exc:  # pylint: disable=broad-except
                last_error = exc
                if attempt + 1 < tries:
                    delays = self.PERSIST_RETRY_DELAYS_SECONDS
                    delay = delays[min(attempt, len(delays) - 1)] if delays else 0
                    logger.warning(
                        "Failed to persist ingress queue item; retrying",
                        item_id=item.id,
                        attempt=attempt + 1,
                        error=str(exc),
                    )
                    await asyncio.sleep(delay)
                continue
            with self.lock:
                self._unsaved_item_ids.discard(item.id)
            return True

        with self.lock:
            self._unsaved_item_ids.add(item.id)
        if record_failure:
            logger.error(
                "Ingress queue item could not be saved; the database row is out of date",
                item_id=item.id,
                status=item.status,
                file_path=item.file_path,
                proposed_path=item.proposed_path,
                attempts=tries,
                error=str(last_error),
            )
            if item.status == QUEUE_COMPLETED:
                await self._record_unsaved_filed_row(item, last_error)
        return False

    async def _record_unsaved_filed_row(self, item: IngressQueueItem, error: Optional[BaseException]) -> None:
        """Leave a trace in ingest_operations: the file was filed, its queue row does not say so."""
        from db.models import IngestOperation

        try:
            async with self.db_session_factory() as session:
                session.add(IngestOperation(
                    id=str(uuid.uuid4()),
                    queue_item_id=item.id,
                    assignment_id=item.assignment_id,
                    op=self.OP_QUEUE_ROW_UNSAVED,
                    src=item.file_path,
                    dst=item.proposed_path,
                    status="failed",
                    error=f"queue row not saved after the file was filed: {error}",
                    created_at=datetime.now(timezone.utc),
                ))
                await session.commit()
        except Exception as exc:  # pylint: disable=broad-except
            logger.error("Could not record the unsaved queue row either", item_id=item.id, error=str(exc))

    async def flush_unsaved_items(self) -> int:
        """Try once more to save every item whose row write failed. Returns how many were saved."""
        with self.lock:
            ids = list(self._unsaved_item_ids)
        saved = 0
        for item_id in ids:
            with self.lock:
                item = self.items_by_id.get(item_id)
                if item is None:
                    self._unsaved_item_ids.discard(item_id)
                    continue
                if item_id in self._claimed_ids:
                    continue  # its holder saves it when it finishes
            if await self._persist_queue_item(item, attempts=1, record_failure=False):
                saved += 1
                logger.info("Unsaved ingress queue item saved", item_id=item.id, status=item.status)
        return saved

    # Row statuses a filed file's row can be stuck in when the write after the move failed.
    RECONCILE_STATUSES = (
        QUEUE_PENDING, QUEUE_PROCESSING, QUEUE_AUTO_ASSIGNED, QUEUE_NEEDS_REVIEW, QUEUE_FAILED,
    )

    async def reconcile_filed_rows(self) -> Dict[str, Any]:
        """Close open rows whose file the operations log shows was filed.

        Finds rows still open while a recorded move of theirs is done and not undone, its source
        (the row's file_path) is gone and its destination exists. The row is set ``completed`` at
        the destination, as the write after the move would have done. Runs at startup, before the
        processor; anything else (the file is back at its source, the destination is missing, the
        move was undone) is left alone.
        """
        summary: Dict[str, Any] = {"found": 0, "repaired": 0, "items": []}
        if self.db_session_factory is None:
            return summary
        from db.models import IngestOperation
        from services.ingest_operations import OP_MOVE, STATUS_DONE

        async with self.db_session_factory() as session:
            pairs = list((await session.execute(
                select(DBIngressQueueItem, IngestOperation.dst)
                .join(IngestOperation, IngestOperation.queue_item_id == DBIngressQueueItem.id)
                .where(
                    DBIngressQueueItem.status.in_(self.RECONCILE_STATUSES),
                    IngestOperation.op == OP_MOVE,
                    IngestOperation.status == STATUS_DONE,
                    IngestOperation.undone_at.is_(None),
                    IngestOperation.src == DBIngressQueueItem.file_path,
                )
                .order_by(IngestOperation.created_at)
            )).all())
        by_id: Dict[str, Tuple[Any, str]] = {}
        for row, dst in pairs:
            if dst:
                by_id[str(row.id)] = (row, str(dst))  # the latest move of the file wins

        def _filed(src: str, dst: str) -> bool:
            return not os.path.exists(src) and os.path.isfile(dst)

        for item_id, (row, dst) in by_id.items():
            if not await asyncio.to_thread(_filed, str(row.file_path), dst):
                continue
            summary["found"] += 1
            with self.lock:
                tracked = self.items_by_id.get(item_id)
                if tracked is not None:
                    try:
                        self.claim_locked(tracked)
                    except QueueItemBusy:
                        continue
            if tracked is None:
                payload = queue_item_from_row(row)
                if payload is None:
                    continue
                item = IngressQueueItem(**{k: v for k, v in payload.items() if k in QUEUE_ITEM_FIELDS})
            else:
                item = tracked
            try:
                previous = item.status
                with self.lock:
                    item.status = QUEUE_COMPLETED
                    item.proposed_path = dst
                    item.last_error = None
                    item.processed_at = item.processed_at or time.time()
                if await self._persist_queue_item(item):
                    summary["repaired"] += 1
                    if len(summary["items"]) < 200:
                        summary["items"].append({"id": item_id, "file_path": item.file_path, "library_path": dst})
                    await self._record_history_event(
                        item, "reconciled_after_move", {"previous_status": previous, "library_path": dst}
                    )
            finally:
                if tracked is not None:
                    self.release_claim(tracked)
        if summary["found"]:
            logger.warning(
                "Ingress rows left open after their file was filed were repaired from the operations log",
                found=summary["found"],
                repaired=summary["repaired"],
            )
        return summary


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

    @staticmethod
    def _infer_source_media_type(source_root: str) -> Optional[str]:
        """Infer whether a source root is likely a TV show based on its structure."""
        normalized_root = os.path.abspath(source_root).replace("\\", "/")
        if re.search(r"/Season\s+\d+(?:/|$)", normalized_root, re.IGNORECASE):
            return "episode"

        try:
            for name in os.listdir(source_root):
                full_path = os.path.join(source_root, name)
                if os.path.isdir(full_path) and re.match(r"^Season\s+\d+$", name, re.IGNORECASE):
                    return "episode"
        except OSError:
            return None

        return None

    def _has_active_items_for_source_root(self, source_root: str, current_item_id: str) -> bool:
        """Check if sibling queue items from the same source root are still unresolved."""
        source_root_abs = os.path.abspath(source_root)
        with self.lock:
            for item in self.items_by_id.values():
                if item.id == current_item_id:
                    continue
                if item.status == QUEUE_COMPLETED:
                    continue
                if self._is_within_path(item.file_path, source_root_abs):
                    return True
        return False

    def _repair_missing_source_path(self, item: IngressQueueItem) -> None:
        """Repair a stale source path for a folder an earlier version moved to Unprocessed."""
        current_path = os.path.abspath(item.file_path)
        if os.path.exists(current_path):
            return

        source_root_abs = self._resolve_source_root(item)
        source_root_abs = os.path.abspath(source_root_abs)
        rel_path = None
        try:
            rel_path = os.path.relpath(current_path, source_root_abs)
        except ValueError:
            rel_path = os.path.basename(current_path)

        unprocessed_root = os.path.join(storage_paths.library_root(), settings.folder_unprocessed)
        if not os.path.isdir(unprocessed_root):
            return

        folder_name = os.path.basename(source_root_abs.rstrip(os.sep))
        candidate_roots = []
        for name in os.listdir(unprocessed_root):
            candidate_root = os.path.join(unprocessed_root, name)
            if not os.path.isdir(candidate_root):
                continue
            if name == folder_name or name.startswith(f"{folder_name} ("):
                candidate_roots.append(candidate_root)

        for candidate_root in candidate_roots:
            candidate_path = os.path.join(candidate_root, rel_path)
            if os.path.exists(candidate_path):
                item.file_path = candidate_path
                item.file_name = os.path.basename(candidate_path)
                logger.info(
                    "Repaired stale ingress source path",
                    item_id=item.id,
                    old_path=current_path,
                    new_path=candidate_path,
                )
                return

    @staticmethod
    def _contains_files(root_path: str) -> bool:
        """Return True if any file exists under root_path."""
        for _, _, files in os.walk(root_path):
            if files:
                return True
        return False

    @staticmethod
    def _contains_video_files(root_path: str) -> bool:
        """Return True when root_path still contains any processable video file."""
        video_exts = {value.lower() for value in settings.supported_video_extensions}
        for _, _, files in os.walk(root_path):
            for name in files:
                if os.path.splitext(name)[1].lower() in video_exts:
                    return True
        return False

    @staticmethod
    def _prune_empty_tree(root_path: str) -> int:
        """Delete empty directories in root_path bottom-up."""
        removed = 0
        if not os.path.isdir(root_path):
            return removed

        for current_root, dirs, _ in os.walk(root_path, topdown=False):
            for dirname in dirs:
                dir_path = os.path.join(current_root, dirname)
                try:
                    os.rmdir(dir_path)
                    removed += 1
                except OSError:
                    continue

        try:
            os.rmdir(root_path)
            removed += 1
        except OSError:
            pass

        return removed

    @staticmethod
    def _resolve_target_media_root(proposed_path: Optional[str]) -> Optional[str]:
        """Resolve the parent movie/show folder for passthrough files.

        Only an absolute path, which is where a file was actually organized,
        qualifies. A proposal is relative to the library root, and resolving it
        here would point into the process working directory.
        """
        if not proposed_path or not os.path.isabs(proposed_path):
            return None

        candidate = os.path.abspath(proposed_path)
        if os.path.splitext(candidate)[1]:
            candidate = os.path.dirname(candidate)

        leaf = os.path.basename(candidate.rstrip(os.sep))
        if re.match(r"^Season\s+\d+$", leaf, re.IGNORECASE):
            candidate = os.path.dirname(candidate.rstrip(os.sep))

        return candidate or None

    @staticmethod
    def _merge_directory_contents(source_root: str, destination_root: str) -> int:
        """Move remaining files into destination_root, preserving relative structure."""
        moved_count = 0
        os.makedirs(destination_root, exist_ok=True)

        for name in os.listdir(source_root):
            source_path = os.path.join(source_root, name)
            destination_path = os.path.join(destination_root, name)

            if os.path.isdir(source_path):
                if os.path.isdir(destination_path):
                    moved_count += IngressQueueService._merge_directory_contents(source_path, destination_path)
                    try:
                        os.rmdir(source_path)
                    except OSError:
                        pass
                    continue
                shutil.move(source_path, destination_path)
                moved_count += 1
                continue

            if os.path.exists(destination_path):
                stem, ext = os.path.splitext(name)
                suffix = 2
                while True:
                    alt_path = os.path.join(destination_root, f"{stem} ({suffix}){ext}")
                    if not os.path.exists(alt_path):
                        destination_path = alt_path
                        break
                    suffix += 1

            shutil.move(source_path, destination_path)
            moved_count += 1

        return moved_count

    async def _finalize_source_folder(self, item: IngressQueueItem) -> None:
        """``_finalize_source_folder_sync`` in a worker thread: it walks and moves files on the NAS."""
        await asyncio.to_thread(self._finalize_source_folder_sync, item)

    def _finalize_source_folder_sync(self, item: IngressQueueItem) -> None:
        """Clean up source folder after successful organization.

        Behavior:
        - If the source root has no files left: remove empty directories.
        - If only non-video files remain (subtitles, artwork, NFOs): merge them
          into the folder the file was organized to.
        - Otherwise the folder stays where it is. It still holds videos the
          queue has not organized (or files with nowhere to go), and moving it
          elsewhere would cut them off from their folder context. It used to be
          moved under ``<library>/Unprocessed``.
        """
        source_root = self._resolve_source_root(item)
        source_root_abs = os.path.abspath(source_root)

        if not os.path.isdir(source_root_abs):
            return

        ingress_root_abs = os.path.abspath(item.ingress_path or os.path.dirname(item.file_path))
        if not self._is_within_path(source_root_abs, ingress_root_abs):
            return

        if self._has_active_items_for_source_root(source_root_abs, item.id):
            return

        try:
            if not self._contains_files(source_root_abs):
                removed_count = self._prune_empty_tree(source_root_abs)
                if removed_count:
                    logger.info(
                        "Pruned empty ingress source directories",
                        item_id=item.id,
                        source_root=source_root_abs,
                        removed_count=removed_count,
                    )
                return

            target_media_root = self._resolve_target_media_root(item.proposed_path)
            if target_media_root and not self._contains_video_files(source_root_abs):
                moved_count = self._merge_directory_contents(source_root_abs, target_media_root)
                removed_count = self._prune_empty_tree(source_root_abs)
                logger.info(
                    "Moved remaining non-video ingress files into organized target",
                    item_id=item.id,
                    source_root=source_root_abs,
                    target_root=target_media_root,
                    moved_count=moved_count,
                    removed_count=removed_count,
                )
                return

            logger.info(
                "Leaving ingress source folder in place after organization",
                item_id=item.id,
                source_root=source_root_abs,
                holds_videos=self._contains_video_files(source_root_abs),
            )
        except Exception as exc:
            logger.warning(
                "Failed to finalize ingress source folder",
                item_id=item.id,
                source_root=source_root_abs,
                error=str(exc),
            )