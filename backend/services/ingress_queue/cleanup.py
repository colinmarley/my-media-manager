"""
Clean-up: rows whose file is gone, and source folders after organizing.

Closes rows whose file is already in the library, tracks and clears rows whose file
left the ingest folder, and prunes or merges what is left of a source folder once
its files are organized.
"""

import asyncio
import fnmatch
import json
import os
import re
import shutil
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy import select, update

from config.settings import settings
from db.models import IngressQueueItem as DBIngressQueueItem
from services import storage_paths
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


class CleanupMixin(QueueBase):
    """Closing rows whose file left the ingest folder, and tidying a source folder after organizing."""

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
    def _rip_delivery_in_progress(root_path: str) -> bool:
        """Whether disc-ripper-service is still delivering into root_path.

        The ripper copies each file to ``.<name>.<hex8>.partial`` and renames it when
        the copy is done, and keeps its ``_rip_manifest.<job8>.json`` at status
        ``delivering`` until the last file is in. Sweeping the folder in between
        takes the copy away from under it and fails the rip (Generation Kill,
        2026-12-03: the half-delivered E02 ended up in the library as a .partial).
        """
        from services.rip_records import MANIFEST_GLOB

        for current_root, _dirs, files in os.walk(root_path):
            for name in files:
                if name.lower().endswith(".partial"):
                    return True
                if not fnmatch.fnmatch(name, MANIFEST_GLOB):
                    continue
                try:
                    with open(os.path.join(current_root, name), encoding="utf-8") as handle:
                        status = json.load(handle).get("status")
                except (OSError, ValueError, AttributeError):
                    continue
                if status == "delivering":
                    return True
        return False

    def _rip_paths_expected_under(self, root_path: str) -> bool:
        """Whether a registered rip still has files to deliver under root_path."""
        with self.lock:
            expected = list(self.rip_expected_paths)
        return any(self._is_within_path(path, root_path) for path in expected)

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
                    moved_count += CleanupMixin._merge_directory_contents(source_path, destination_path)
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
            if self._rip_paths_expected_under(source_root_abs) or self._rip_delivery_in_progress(source_root_abs):
                # The next organized file from this rip finalizes the folder again.
                logger.info(
                    "Leaving ingress source folder in place while a rip is still delivering",
                    item_id=item.id,
                    source_root=source_root_abs,
                )
                return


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
