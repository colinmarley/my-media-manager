"""
Restoring queue state from Postgres.

Startup restore of unfinished rows and the completed rows that anchor them, the
path index, on-demand hydration of single items or folders, and the startup repair
of rows whose file the operations log shows was filed.
"""

import asyncio
import os
import time
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from sqlalchemy import select

from db.models import IngressQueueItem as DBIngressQueueItem
from services.ingress_queue.models import (
    PATH_INDEX_GONE,
    QUEUE_AUTO_ASSIGNED,
    QUEUE_COMPLETED,
    QUEUE_DISMISSED,
    QUEUE_FAILED,
    QUEUE_IGNORED,
    QUEUE_ITEM_FIELDS,
    QUEUE_NEEDS_REVIEW,
    QUEUE_PENDING,
    QUEUE_PROCESSING,
    IngressQueueItem,
    QueueItemBusy,
    queue_item_from_row,
)
from services.ingress_queue.base import QueueBase
from utils.logging import logger


class RestoreMixin(QueueBase):
    """Rebuilding the in-memory queue from Postgres (startup, on demand) and repairing filed rows."""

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
