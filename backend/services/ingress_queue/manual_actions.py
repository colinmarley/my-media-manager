"""
Manual actions on queue items.

Accept (mark complete), manual assign, ignore, dismiss, mark failed, retry, put back,
and the classification / extras-type overrides a reviewer sets.
"""

import os
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from services.ingress_queue import models
from services.ingress_queue.models import (
    HOLD_REASON_KEY,
    QUEUE_AUTO_ASSIGNED,
    QUEUE_COMPLETED,
    QUEUE_DISMISSED,
    QUEUE_FAILED,
    QUEUE_IGNORED,
    QUEUE_NEEDS_REVIEW,
    QUEUE_PENDING,
    QUEUE_PROCESSING,
    QUEUE_TERMINAL_STATUSES,
    VALID_CLASSIFICATION_OVERRIDES,
    IngressQueueItem,
)
from services.ingress_queue.base import QueueBase
from utils.logging import logger


class ManualActionsMixin(QueueBase):
    """What a person does to an item: accept, assign, ignore, dismiss, retry, restore, reclassify."""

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
            item.media_duration_ms = models._get_file_duration(item.file_path)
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
