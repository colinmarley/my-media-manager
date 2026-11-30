"""
Data retention job — keeps the database from growing without limit.

Deletes expired sessions and mobile tokens, old ingress processing history,
old *completed* ingress queue items and, once ``retention_closed_queue_enabled``
is on, old closed queue rows whose file has left the ingest folder:

=====================  ==================================================  ===================================
target                 rows                                                window (setting, default)
=====================  ==================================================  ===================================
ingress_queue_completed  ``completed``                                     retention_completed_queue_days, 90
ingress_queue_ignored  ``ignored`` by a person, file gone from ingest      retention_ignored_queue_days, 365
ingress_queue_dismissed  ``dismissed``, file gone from ingest              retention_dismissed_queue_days, 365
ingress_queue_gone     ``ignored`` because the file left (Clear missing)   retention_gone_queue_days, 180
deleted_records        snapshots of deleted catalog records (Activity)     retention_deleted_records_days, 180
=====================  ==================================================  ===================================

The window counts from when the row was closed (``processed_at``, else
``updated_at``). "File gone" is what the missing-file sweep recorded
(``file_missing_since``); an ignored or dismissed row whose file is still in the
ingest folder is kept, because that row is what keeps the file from being
queued (and possibly filed) again, and the Activity page can still put it back.

Never deleted: ``needs_review``, ``failed``, ``pending``, ``auto_assigned`` and
``processing`` rows (decisions still to make, or work in progress), and any
queue row with a recorded move that is done and not undone: the Activity
page's undo of a filed item needs the row.

Runs once on startup and then every ``retention_interval_hours`` from the
lifespan in main.py. With ``retention_dry_run`` enabled it only counts the
rows it would delete; the closed-row targets are only counted while
``retention_closed_queue_enabled`` is off. ``retention_preview`` counts with
any windows, for GET /api/ingress/retention/preview.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional

from sqlalchemy import delete, exists, func, or_, select

from config.settings import settings
from db.models import (
    DeletedRecord,
    IngestOperation,
    IngressProcessingHistory,
    IngressQueueItem,
    MobileToken,
    Session,
)
from utils.logging import logger

# Same text as IngressQueueService.MISSING_CLEARED_NOTE: rows closed because the file left the ingest folder.
GONE_NOTE = "File is no longer in the ingest folder"

# Deleted only while retention_closed_queue_enabled is on; counted otherwise.
CLOSED_QUEUE_TARGETS = ("ingress_queue_ignored", "ingress_queue_dismissed", "ingress_queue_gone")


def _closed_before(cutoff: datetime):
    return func.coalesce(IngressQueueItem.processed_at, IngressQueueItem.updated_at) < cutoff


def _no_undoable_move():
    """The row has no recorded move that is done and not undone (undo of a filed item needs the row)."""
    return ~exists().where(
        IngestOperation.queue_item_id == IngressQueueItem.id,
        IngestOperation.op == "move",
        IngestOperation.status == "done",
        IngestOperation.undone_at.is_(None),
    )


def _file_gone():
    return IngressQueueItem.file_missing_since.is_not(None)


def retention_targets(
    now: datetime,
    *,
    history_days: int,
    completed_queue_days: int,
    ignored_queue_days: Optional[int] = None,
    dismissed_queue_days: Optional[int] = None,
    gone_queue_days: Optional[int] = None,
    deleted_records_days: Optional[int] = None,
) -> Dict[str, tuple]:
    """Return ``{name: (model, where_clause)}`` for every retention target.

    A closed-row window that is None or not positive leaves that target out.
    """
    history_cutoff = now - timedelta(days=history_days)
    queue_cutoff = now - timedelta(days=completed_queue_days)
    targets = {
        "sessions": (Session, Session.expires_at < now),
        "mobile_tokens": (MobileToken, MobileToken.expires_at < now),
        "ingress_processing_history": (
            IngressProcessingHistory,
            IngressProcessingHistory.created_at < history_cutoff,
        ),
        "ingress_queue_completed": (
            IngressQueueItem,
            (IngressQueueItem.status == "completed")
            & _closed_before(queue_cutoff)
            & _no_undoable_move(),
        ),
    }
    if ignored_queue_days and ignored_queue_days > 0:
        targets["ingress_queue_ignored"] = (
            IngressQueueItem,
            (IngressQueueItem.status == "ignored")
            & or_(IngressQueueItem.last_error.is_(None), IngressQueueItem.last_error != GONE_NOTE)
            & _file_gone()
            & _closed_before(now - timedelta(days=ignored_queue_days))
            & _no_undoable_move(),
        )
    if dismissed_queue_days and dismissed_queue_days > 0:
        targets["ingress_queue_dismissed"] = (
            IngressQueueItem,
            (IngressQueueItem.status == "dismissed")
            & _file_gone()
            & _closed_before(now - timedelta(days=dismissed_queue_days))
            & _no_undoable_move(),
        )
    if gone_queue_days and gone_queue_days > 0:
        targets["ingress_queue_gone"] = (
            IngressQueueItem,
            (IngressQueueItem.status == "ignored")
            & (IngressQueueItem.last_error == GONE_NOTE)
            & _closed_before(now - timedelta(days=gone_queue_days))
            & _no_undoable_move(),
        )
    if deleted_records_days and deleted_records_days > 0:
        targets["deleted_records"] = (
            DeletedRecord,
            DeletedRecord.deleted_at < now - timedelta(days=deleted_records_days),
        )
    return targets


def _pick(value: Optional[int], default: int) -> int:
    return default if value is None else value


async def run_retention(
    db_session_factory,
    *,
    now: Optional[datetime] = None,
    dry_run: Optional[bool] = None,
    history_days: Optional[int] = None,
    completed_queue_days: Optional[int] = None,
    ignored_queue_days: Optional[int] = None,
    dismissed_queue_days: Optional[int] = None,
    gone_queue_days: Optional[int] = None,
    closed_queue_enabled: Optional[bool] = None,
    deleted_records_days: Optional[int] = None,
) -> Dict[str, int]:
    """Run one retention pass and return the row count per target (deleted, or counted when not deleting)."""
    now = now or datetime.now(timezone.utc)
    dry_run = settings.retention_dry_run if dry_run is None else dry_run
    closed_queue_enabled = (
        settings.retention_closed_queue_enabled if closed_queue_enabled is None else closed_queue_enabled
    )
    targets = retention_targets(
        now,
        history_days=_pick(history_days, settings.retention_ingress_history_days),
        completed_queue_days=_pick(completed_queue_days, settings.retention_completed_queue_days),
        ignored_queue_days=_pick(ignored_queue_days, settings.retention_ignored_queue_days),
        dismissed_queue_days=_pick(dismissed_queue_days, settings.retention_dismissed_queue_days),
        gone_queue_days=_pick(gone_queue_days, settings.retention_gone_queue_days),
        deleted_records_days=_pick(deleted_records_days, settings.retention_deleted_records_days),
    )

    counts: Dict[str, int] = {}
    counted_only: Dict[str, int] = {}
    async with db_session_factory() as db:
        for name, (model, where) in targets.items():
            count_only = dry_run or (name in CLOSED_QUEUE_TARGETS and not closed_queue_enabled)
            if count_only:
                result = await db.execute(select(func.count()).select_from(model).where(where))
                counts[name] = int(result.scalar() or 0)
                if not dry_run:
                    counted_only[name] = counts[name]
            else:
                result = await db.execute(delete(model).where(where))
                counts[name] = int(result.rowcount or 0)
        if not dry_run:
            await db.commit()

    deleted = {name: value for name, value in counts.items() if name not in counted_only}
    logger.info(
        "Retention dry run: rows that would be deleted" if dry_run else "Retention: rows deleted",
        dry_run=dry_run,
        **(counts if dry_run else deleted),
    )
    if counted_only and any(counted_only.values()):
        logger.info(
            "Retention: closed Inbox rows that would be deleted once "
            "MEDIA_LIBRARY_RETENTION_CLOSED_QUEUE_ENABLED is on",
            **counted_only,
        )
    return counts


async def retention_preview(db_session_factory, **windows: Optional[int]) -> Dict[str, object]:
    """What a retention pass would delete with these windows (settings for any left out). Deletes nothing."""
    resolved = {
        "history_days": _pick(windows.get("history_days"), settings.retention_ingress_history_days),
        "completed_queue_days": _pick(windows.get("completed_queue_days"), settings.retention_completed_queue_days),
        "ignored_queue_days": _pick(windows.get("ignored_queue_days"), settings.retention_ignored_queue_days),
        "dismissed_queue_days": _pick(windows.get("dismissed_queue_days"), settings.retention_dismissed_queue_days),
        "gone_queue_days": _pick(windows.get("gone_queue_days"), settings.retention_gone_queue_days),
        "deleted_records_days": _pick(windows.get("deleted_records_days"), settings.retention_deleted_records_days),
    }
    counts = await run_retention(db_session_factory, dry_run=True, closed_queue_enabled=True, **resolved)
    return {
        "counts": counts,
        "windows": resolved,
        "closed_queue_enabled": bool(settings.retention_closed_queue_enabled),
        "dry_run_setting": bool(settings.retention_dry_run),
    }


async def run_retention_loop(db_session_factory, interval_hours: Optional[int] = None):
    """Run retention now, then once per interval, until cancelled."""
    from services.job_status import RETENTION, job_status

    interval_seconds = max(1, interval_hours or settings.retention_interval_hours) * 3600
    while True:
        try:
            with job_status.track(RETENTION) as run:
                counts = await run_retention(db_session_factory)
                run.summary = retention_summary(
                    counts,
                    dry_run=bool(settings.retention_dry_run),
                    closed_queue_enabled=bool(settings.retention_closed_queue_enabled),
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error("Retention job failed", error=str(exc))
        await asyncio.sleep(interval_seconds)


def retention_summary(counts: Dict[str, int], dry_run: bool = False, closed_queue_enabled: bool = True) -> str:
    """ "Deleted: 3 sessions, 12 ingress processing history" for Settings; counted-only targets apart."""
    def words(items) -> str:
        return ", ".join(f"{int(value)} {name.replace('_', ' ')}" for name, value in items if value)

    if dry_run:
        listed = words(counts.items())
        return f"Dry run, would delete: {listed}" if listed else "Dry run, nothing to delete"
    counted = [(n, v) for n, v in counts.items() if n in CLOSED_QUEUE_TARGETS and not closed_queue_enabled]
    deleted = [(n, v) for n, v in counts.items() if (n, v) not in counted]
    parts = []
    if words(deleted):
        parts.append(f"Deleted: {words(deleted)}")
    if words(counted):
        parts.append(f"counted only (closed-item clean-up is off): {words(counted)}")
    return "; ".join(parts) if parts else "Nothing to delete"
