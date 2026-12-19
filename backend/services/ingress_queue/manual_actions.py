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

    # ------------------------------------------------------------------
    # The rip review: ripped extras and episodes waiting for a person
    # ------------------------------------------------------------------

    @staticmethod
    def rip_title_is_show(item: IngressQueueItem) -> bool:
        """The ripped title belongs to a TV show."""
        parsed_info = item.parsed_info or {}
        rip = parsed_info.get("rip") if isinstance(parsed_info.get("rip"), dict) else {}
        if rip.get("media_type"):
            return rip.get("media_type") == "show"
        match_type = str((item.best_match or {}).get("media_type") or "").lower()
        return parsed_info.get("media_type") == "episode" or match_type in ("episode", "series")

    @staticmethod
    def rip_title_kind(item: IngressQueueItem) -> Optional[str]:
        """``extra`` (filed as a special feature), ``episode`` (a show's other titles) or None."""
        parsed_info = item.parsed_info or {}
        override = item.classification_override or parsed_info.get("classification_override")
        if override == "special_feature":
            return "extra"
        if ManualActionsMixin.rip_title_is_show(item):
            return "episode"
        return None

    @staticmethod
    def is_held_rip_title(item: IngressQueueItem) -> bool:
        """A ripped extra or show title waiting in review for a person to confirm it.

        A movie's main feature is never listed here (it has nothing to confirm in this review).
        """
        from services import rip_records

        parsed_info = item.parsed_info or {}
        rip = parsed_info.get("rip")
        if item.status != QUEUE_NEEDS_REVIEW or not isinstance(rip, dict) or rip_records.is_confirmed(parsed_info):
            return False
        is_extra = (
            bool(parsed_info.get("extras_category") or rip.get("content_type"))
            and parsed_info.get("classification_override") == "special_feature"
        )
        return is_extra or ManualActionsMixin.rip_title_is_show(item)

    # The older names, for callers that only knew extras.
    is_held_extra = is_held_rip_title

    def held_rip_titles(self) -> List[Dict[str, Any]]:
        """The ripped titles waiting in review: newest rip first, each rip's titles in disc order."""
        with self.lock:
            items = [self.items_by_id[item_id] for item_id in self.item_order]
            held = [self._item_view(item) for item in items if self.is_held_rip_title(item)]

        def rip_of(view: Dict[str, Any]) -> Dict[str, Any]:
            rip = (view.get("parsed_info") or {}).get("rip")
            return rip if isinstance(rip, dict) else {}

        newest: Dict[str, float] = {}
        for view in held:
            rip_id = str(rip_of(view).get("rip_id") or "")
            newest[rip_id] = max(newest.get(rip_id, 0.0), float(view.get("detected_at") or 0))

        def order(view: Dict[str, Any]) -> Tuple[Any, ...]:
            rip = rip_of(view)
            rip_id = str(rip.get("rip_id") or "")
            index = rip.get("title_index")
            return (
                -newest.get(rip_id, 0.0),
                rip_id,
                index if isinstance(index, int) else 1 << 30,
                str(view.get("file_name") or "").lower(),
            )

        return sorted(held, key=order)

    held_extras = held_rip_titles

    @staticmethod
    def _int_or_error(value: Any, what: str, minimum: int = 0) -> int:
        if isinstance(value, bool):
            raise ValueError(f"The {what} must be a whole number")
        try:
            number = int(value)
        except (TypeError, ValueError):
            raise ValueError(f"The {what} must be a whole number") from None
        if number != value and not (isinstance(value, str) and value.strip().isdigit()):
            raise ValueError(f"The {what} must be a whole number")
        if number < minimum:
            raise ValueError(f"The {what} cannot be below {minimum}")
        return number

    @staticmethod
    def _set_episode_numbers(
        parsed_info: Dict[str, Any],
        season: Any,
        episode: Any,
        episode_end: Any,
        end_given: bool,
    ) -> Optional[int]:
        """Write an episode assignment into ``parsed_info`` (in place); returns the last episode kept.

        ``season`` / ``episode`` replace the stored ones when not None. The last episode of a
        multi-episode file: an explicit value (``end_given``, None included) is the reviewer's;
        otherwise the end already stored is kept only while the episode is still the same.
        """
        episode_before = parsed_info.get("episode")
        parsed_info.pop("unknown_episode", None)
        if season is not None:
            parsed_info["season"] = season
        if episode is not None:
            parsed_info["episode"] = episode
        current = parsed_info.get("episode")
        if end_given:
            end = episode_end
        elif current == episode_before:
            end = parsed_info.get("episode_end")
        else:
            end = None
        if not isinstance(end, int) or not isinstance(current, int) or end <= current:
            end = None
        if end is None:
            parsed_info.pop("episode_end", None)
        else:
            parsed_info["episode_end"] = end
        return end

    async def update_rip_review(
        self,
        item_id: str,
        *,
        kind: Optional[str] = None,
        category: Optional[str] = None,
        name: Optional[str] = None,
        scope: Optional[str] = None,
        season: Any = None,
        episode: Any = None,
        episode_end: Any = None,
        episode_title: Optional[str] = None,
        confirmed: bool = False,
        episode_end_given: Optional[bool] = None,
    ) -> Optional[IngressQueueItem]:
        """Change what a ripped title is filed as, and optionally confirm it.

        ``kind`` turns the title into an ``extra`` (with its type ``category``, file ``name`` and,
        for a show, ``scope`` / ``season``) or an ``episode`` of its show (``season``, ``episode``,
        ``episode_end``, ``episode_title``). Without ``kind`` the other fields change the title as
        it is. ``confirmed`` marks it as checked by a person, which ends the hold; the caller then
        files it. Every change re-proposes the library path. ``episode_end_given`` says whether an
        ``episode_end`` of None means "no last episode"; by default an end not given is kept while
        the episode stays the same (as in ``manual_assign_item``).

        Returns None for an unknown item; raises ValueError (plain message) for bad input and
        QueueItemBusy while another action holds the item.
        """
        from services import rip_records
        from services.extras_taxonomy import CATEGORIES, clean_extra_name

        if kind not in (None, "extra", "episode"):
            raise ValueError(f"Unknown kind '{kind}': use 'extra' or 'episode'")
        if category is not None and category != "" and category not in CATEGORIES:
            raise ValueError(f"Unknown category: {category}")
        if scope is not None and scope not in ("season", "series"):
            raise ValueError(f"Unknown scope '{scope}': use 'season' or 'series'")
        season = None if season is None else self._int_or_error(season, "season")
        episode = None if episode is None else self._int_or_error(episode, "episode number")
        episode_end = None if episode_end is None else self._int_or_error(episode_end, "last episode number")

        await self.hydrate_item(item_id)
        with self.lock:
            item = self.items_by_id.get(item_id)
            if item is None:
                return None
            self.claim_locked(item)
            stale_keys = self._item_proposal_keys(item)

        try:
            with self.lock:
                changes = self._apply_rip_review(
                    item, kind, category, name, scope, season, episode, episode_end, episode_title, confirmed,
                    episode_end_given if episode_end_given is not None else episode_end is not None,
                    CATEGORIES, clean_extra_name, rip_records,
                )

            if item.media_duration_ms is None and item.best_match:
                item.media_duration_ms = models._get_file_duration(item.file_path)
            await self._store_proposals(stale_keys | self._item_proposal_keys(item), skip_persist={item.id})
            await self._persist_queue_item(item)
            await self._record_history_event(item, "rip_review_updated", changes)
        finally:
            self.release_claim(item)
        return item

    def _apply_rip_review(
        self,
        item: IngressQueueItem,
        kind: Optional[str],
        category: Optional[str],
        name: Optional[str],
        scope: Optional[str],
        season: Optional[int],
        episode: Optional[int],
        episode_end: Optional[int],
        episode_title: Optional[str],
        confirmed: bool,
        end_given: bool,
        categories: List[str],
        clean_extra_name: Any,
        rip_records: Any,
    ) -> Dict[str, Any]:
        """The in-memory part of :meth:`update_rip_review` (caller holds the lock). Returns the changes."""
        parsed_info = dict(item.parsed_info or {})
        best_match = dict(item.best_match) if isinstance(item.best_match, dict) and item.best_match else None
        is_show = self.rip_title_is_show(item)
        current = self.rip_title_kind(item)
        target = kind or current
        changes: Dict[str, Any] = {"kind": target, "confirmed": bool(confirmed)}

        if target == "extra":
            if category:
                parsed_info["extras_category"] = category
                changes["category"] = category
            if name is not None:
                if str(name).strip() == "":
                    parsed_info.pop("extras_name", None)
                    changes["name"] = None
                else:
                    extension = os.path.splitext(item.file_name or "")[1]
                    parsed_info["extras_name"] = clean_extra_name(name, extension)
                    changes["name"] = parsed_info["extras_name"]
            if is_show:
                if season is not None:
                    parsed_info["season"] = season
                    changes["season"] = season
                if scope is not None:
                    parsed_info["extras_scope"] = scope
                    changes["scope"] = scope
                if parsed_info.get("extras_scope") not in ("season", "series"):
                    parsed_info["extras_scope"] = "season" if parsed_info.get("season") is not None else "series"
                if parsed_info["extras_scope"] == "season" and parsed_info.get("season") is None:
                    raise ValueError("A season-level extra needs a season number")
            elif scope == "season" or season is not None:
                raise ValueError("A movie's extra has no season")
            if confirmed and parsed_info.get("extras_category") not in categories:
                raise ValueError("Choose the extra's type before confirming it")

            parsed_info["classification_override"] = override = "special_feature"
            for key in ("episode", "episode_end", "episode_title", "unknown_episode"):
                parsed_info.pop(key, None)
            if best_match is not None:
                for key in ("episode", "episode_end", "episode_title", "unknown_episode_number"):
                    best_match.pop(key, None)
                if is_show:
                    best_match["season"] = parsed_info.get("season")
            review: Dict[str, Any] = {"kind": "extra"}
            if is_show:
                review["season"] = parsed_info.get("season")
            if confirmed:
                parsed_info["extras_confirmed"] = True
        elif target == "episode":
            if not is_show:
                raise ValueError("Only a TV show's title can be an episode")
            parsed_info.pop("classification_override", None)
            override = None
            for key in ("extras_category", "extras_name", "extras_scope", "extras_confirmed"):
                parsed_info.pop(key, None)
            parsed_info["media_type"] = "episode"
            end = self._set_episode_numbers(parsed_info, season, episode, episode_end, end_given)
            if episode_title is not None:
                title = str(episode_title).strip()
                if title:
                    parsed_info["episode_title"] = title
                else:
                    parsed_info.pop("episode_title", None)
            if confirmed and (parsed_info.get("season") is None or parsed_info.get("episode") is None):
                raise ValueError("Give the season and episode number before confirming this episode")
            changes.update({
                "season": parsed_info.get("season"), "episode": parsed_info.get("episode"),
                "episode_end": end, "episode_title": parsed_info.get("episode_title"),
            })
            if best_match is not None:
                best_match.pop("unknown_episode_number", None)
                if str(best_match.get("media_type") or "").lower() not in ("episode", "series"):
                    best_match["media_type"] = "episode"
                best_match["season"] = parsed_info.get("season")
                best_match["episode"] = parsed_info.get("episode")
                best_match["episode_end"] = end
                if parsed_info.get("episode_title"):
                    best_match["episode_title"] = parsed_info["episode_title"]
                else:
                    best_match.pop("episode_title", None)
            review = {
                "kind": "episode",
                "season": parsed_info.get("season"),
                "episode": parsed_info.get("episode"),
                "episode_end": end,
                "episode_title": parsed_info.get("episode_title"),
            }
        else:
            raise ValueError("This title is neither an extra nor a TV episode, so there is nothing to review here")

        parsed_info["rip_review"] = review
        if confirmed:
            parsed_info["rip_confirmed"] = True
            # A reviewer decided where this file goes: the hold has done its job.
            parsed_info.pop(HOLD_REASON_KEY, None)
            parsed_info.pop("review_reason", None)
        elif parsed_info.get("review_reason") in (rip_records.EXTRA_HOLD_REASON, rip_records.EPISODE_HOLD_REASON):
            # The reason shown on the row names what the title is; keep it true after a switch.
            parsed_info["review_reason"] = (
                rip_records.EXTRA_HOLD_REASON if target == "extra" else rip_records.EPISODE_HOLD_REASON
            )
        item.parsed_info = parsed_info
        item.classification_override = override
        if target == "episode":
            item.unknown_episode_label = None
        if best_match is not None:
            item.best_match = best_match
        self._proposal_matches.pop(item.id, None)
        return changes

    async def set_extras_category(
        self,
        item_id: str,
        category: Optional[str],
        confirmed: bool = False,
    ) -> Optional[IngressQueueItem]:
        """Set the type of a held extra and re-propose its library path; ``confirmed`` also
        marks it as checked by a person, so the item is no longer held for it.

        Raises ValueError for an unknown category, or when confirming an extra with no type.
        """
        from services.extras_taxonomy import CATEGORIES

        if category is not None and category not in CATEGORIES:
            raise ValueError(f"Unknown category: {category}")
        return await self.update_rip_review(item_id, kind="extra", category=category, confirmed=confirmed)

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
        parsed_info["media_type"] = normalized_media_type
        # A reviewer decided where this file goes: the hold has done its job.
        parsed_info.pop(HOLD_REASON_KEY, None)
        if normalized_media_type == "episode":
            if unknown_episode:
                parsed_info.pop("season", None)
                parsed_info.pop("episode", None)
                parsed_info.pop("episode_end", None)
                parsed_info["unknown_episode"] = True
                episode_end = None
            else:
                # The last episode of a multi-episode file. An explicit value (or an
                # explicit None) is the reviewer's; when the caller says nothing, the
                # end read from the name is kept only if the episode is still the same.
                episode_end = self._set_episode_numbers(
                    parsed_info,
                    match_payload.get("season"),
                    match_payload.get("episode"),
                    match_payload.get("episode_end"),
                    "episode_end" in match_payload,
                )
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
