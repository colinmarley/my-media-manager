"""
Writing queue items to their Postgres rows.

Retried writes, adopting an existing row for a re-detected file, and the trace left
in ingest_operations when a filed item's row could not be saved.
"""

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from db.models import IngressQueueItem as DBIngressQueueItem
from services.ingress_queue.models import (
    QUEUE_COMPLETED,
    IngressQueueItem,
)
from services.ingress_queue.base import QueueBase
from utils.logging import logger


class PersistenceMixin(QueueBase):
    """Writing queue rows to Postgres, with retries and a trace when a filed item's row is not saved."""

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
