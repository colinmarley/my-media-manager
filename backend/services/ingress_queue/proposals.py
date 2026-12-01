"""
Stored proposals: which items are grouped, refreshing them, and organizing.

A proposal is the proposed path plus the role it implies. It is recomputed for an
item's whole group when one of its members changes, stored on the item and its row,
and resolved once more from disk right before the file is organized.
"""

import asyncio
import os
import re
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from services import storage_paths
from services.path_builder import PathBuilder
from services.ingress_queue import models
from services.ingress_queue.models import (
    QUEUE_COMPLETED,
    QUEUE_IGNORED,
    IngressQueueItem,
)
from services.ingress_queue.base import QueueBase
from utils.logging import logger


class ProposalsMixin(QueueBase):
    """Stored proposals: grouping, refresh, and resolving a destination right before organizing."""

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
            item.media_duration_ms = models._get_file_duration(item.file_path)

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
