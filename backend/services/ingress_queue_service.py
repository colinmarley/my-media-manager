"""
Old import path of the ingress queue service; the code lives in ``services/ingress_queue/``.

Every public name the module used to define is re-exported here. ``settings`` and
``logger`` are too, because tests reach the shared objects through this path.

``_get_file_duration`` is deliberately not re-exported: setting it here would no
longer reach the code that calls it, so a stale patch of
``services.ingress_queue_service._get_file_duration`` fails loudly instead.
Patch ``services.ingress_queue.models._get_file_duration``.
"""

from config.settings import settings
from services.ingress_queue.models import (
    HOLD_REASON_KEY,
    PATH_INDEX_GONE,
    QUEUE_ACTIVE_STATUSES,
    QUEUE_ALL_STATUSES,
    QUEUE_AUTO_ASSIGNED,
    QUEUE_COMPLETED,
    QUEUE_DISMISSED,
    QUEUE_FAILED,
    QUEUE_IGNORED,
    QUEUE_ITEM_FIELDS,
    QUEUE_NEEDS_REVIEW,
    QUEUE_PENDING,
    QUEUE_PROCESSING,
    QUEUE_TERMINAL_STATUSES,
    VALID_CLASSIFICATION_OVERRIDES,
    IngressQueueItem,
    QueueItemBusy,
    queue_item_busy,
    queue_item_from_row,
)
from services.ingress_queue.service import IngressQueueService
from utils.logging import logger

__all__ = [
    "HOLD_REASON_KEY",
    "PATH_INDEX_GONE",
    "QUEUE_ACTIVE_STATUSES",
    "QUEUE_ALL_STATUSES",
    "QUEUE_AUTO_ASSIGNED",
    "QUEUE_COMPLETED",
    "QUEUE_DISMISSED",
    "QUEUE_FAILED",
    "QUEUE_IGNORED",
    "QUEUE_ITEM_FIELDS",
    "QUEUE_NEEDS_REVIEW",
    "QUEUE_PENDING",
    "QUEUE_PROCESSING",
    "QUEUE_TERMINAL_STATUSES",
    "VALID_CLASSIFICATION_OVERRIDES",
    "IngressQueueItem",
    "IngressQueueService",
    "QueueItemBusy",
    "queue_item_busy",
    "queue_item_from_row",
    "logger",
    "settings",
]
