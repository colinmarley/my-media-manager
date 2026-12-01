"""
Shared pieces of the ingress queue: statuses, the queue item, row conversion.

The queue service itself is ``services.ingress_queue.service.IngressQueueService``;
``services.ingress_queue_service`` keeps the old import path working.
"""

import os
from dataclasses import asdict, dataclass, fields as dataclass_fields
from datetime import datetime
from typing import Any, Dict, List, Optional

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
