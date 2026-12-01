"""
Adding files to the ingress queue.

Files reported by the watcher, added by hand, delivered by a rip, or queued to be
held for review.
"""

import asyncio
import glob
import os
import time
import uuid
from typing import Any, Dict, Iterable, List, Optional

from services.ingress_queue.models import (
    HOLD_REASON_KEY,
    QUEUE_COMPLETED,
    QUEUE_IGNORED,
    QUEUE_PENDING,
    QUEUE_PROCESSING,
    IngressQueueItem,
)
from services.ingress_queue.base import QueueBase
from utils.logging import logger


class IntakeMixin(QueueBase):
    """Adding files to the queue: the watcher, manual adds, rips and held files."""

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
