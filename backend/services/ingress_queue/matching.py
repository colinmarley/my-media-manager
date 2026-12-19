"""
Matching: processing pending queue items.

Parses each file, matches it (disc track sets of MakeMKV files included), decides
between auto-assign and review, and picks items for automatic retry.
"""

import asyncio
import os
import re
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from config.settings import settings
from services.auto_matcher_service import AutoMatcherService
from services.disc_track_mapper import (
    ROLE_EPISODE,
    DiscTrackMapper,
    TrackFile,
    is_track_stem,
)
from services.ingress_queue import models
from services.ingress_queue.models import (
    HOLD_REASON_KEY,
    QUEUE_AUTO_ASSIGNED,
    QUEUE_COMPLETED,
    QUEUE_FAILED,
    QUEUE_NEEDS_REVIEW,
    QUEUE_PENDING,
    QUEUE_PROCESSING,
    QUEUE_TERMINAL_STATUSES,
    VALID_CLASSIFICATION_OVERRIDES,
    IngressQueueItem,
)
from services.ingress_queue.base import QueueBase
from utils.logging import logger


class MatchingMixin(QueueBase):
    """Processing pending items: parse, match (disc track sets included), decide review."""

    async def process_next_item(self) -> Optional[IngressQueueItem]:
        """Process the next pending item and update status."""
        with self.lock:
            candidate = self._get_next_pending_item()
            if candidate is None:
                return None

            # Claimed until this run has saved its result, through matching and any auto-filing: a
            # person's accept or assign of the same file waits for it (409) instead of racing it.
            self._claimed_ids.add(candidate.id)
            candidate.status = QUEUE_PROCESSING
            candidate.attempts += 1
            candidate.last_attempt = time.time()
            stale_keys = self._item_proposal_keys(candidate)

        try:
            return await self._process_claimed_item(candidate, stale_keys)
        finally:
            self.release_claim(candidate)

    async def _process_claimed_item(
        self, candidate: IngressQueueItem, stale_keys: Set[Tuple[Any, ...]]
    ) -> IngressQueueItem:
        start_time = time.time()
        try:
            if not self._is_video_file_path(candidate.file_path):
                with self.lock:
                    candidate.parsed_info = {"skipped": True, "reason": "non_video_companion"}
                    candidate.confidence_score = 0
                    candidate.best_match = None
                    candidate.match_candidates = []
                    candidate.status = QUEUE_COMPLETED
                    candidate.last_error = None
                    candidate.processed_at = time.time()

                await self._persist_queue_item(candidate)

                await self._record_history_event(
                    candidate,
                    "skipped_non_video_companion",
                    {
                        "skipped_reason": "non_video_companion",
                        "duration_ms": int((time.time() - start_time) * 1000),
                    },
                )
                return candidate

            # Everything below that reads the NAS (MediaInfo, folder listings) or calls OMDb/TMDB runs in a
            # worker thread: on the event loop it stalled every request while a file was matched.
            if candidate.media_duration_ms is None:
                candidate.media_duration_ms = await asyncio.to_thread(models._get_file_duration, candidate.file_path)

            source_root = self._resolve_source_root(candidate)
            context_folder_name = os.path.basename(source_root.rstrip(os.sep)) or os.path.basename(os.path.dirname(candidate.file_path))
            parsed_info = self.parser.parse_filename(
                candidate.file_name,
                folder_name=context_folder_name,
                file_path=candidate.file_path,
            ).to_dict()
            existing_override = (candidate.parsed_info or {}).get("classification_override") or candidate.classification_override
            if existing_override in VALID_CLASSIFICATION_OVERRIDES:
                parsed_info["classification_override"] = existing_override
                candidate.classification_override = existing_override
            hold_reason = (candidate.parsed_info or {}).get(HOLD_REASON_KEY)
            if hold_reason:
                parsed_info[HOLD_REASON_KEY] = hold_reason

            inferred_media_type = await asyncio.to_thread(self._infer_source_media_type, source_root)
            if inferred_media_type == "episode":
                parsed_info["media_type"] = "episode"
            # What the ripper declared this file to be (title ids, episode, feature or extra) beats
            # anything read back out of its name.
            rip_declaration = await self._rip_declaration_for(candidate, source_root)
            rip_review_reason: Optional[str] = None
            if rip_declaration is not None:
                from services import rip_records
                rip_review_reason = rip_records.apply_declaration(
                    parsed_info,
                    rip_declaration,
                    media_duration_ms=candidate.media_duration_ms,
                    keep_classification=existing_override in VALID_CLASSIFICATION_OVERRIDES,
                    previous=candidate.parsed_info,
                    hold_extras=settings.ingress_hold_rip_extras,
                    hold_episodes=settings.ingress_hold_rip_episodes,
                )
                declared_class = parsed_info.get("classification_override")
                if declared_class in VALID_CLASSIFICATION_OVERRIDES:
                    candidate.classification_override = declared_class
            # A disc-set folder ("Top Gun D2 (1986)", "The.Matrix.Disc.2") needs nothing here: the
            # parser strips the disc marker from the title and reports it as disc_number.
            # A folder of MakeMKV track files (B1_t00.mkv ...) that is a TV disc
            # rip is matched as a set: series from the folder, episodes from
            # track order and durations. Such a mapping is a guess, so it is
            # always held for review with the proposal pre-filled.
            track_result = await asyncio.to_thread(self._match_track_set, candidate, parsed_info)
            force_review_reason: Optional[str] = None
            if track_result is not None:
                match_result, parsed_info["track_mapping"], force_review_reason = track_result
            else:
                parsed_info.pop("track_mapping", None)
                # The matcher compares the file duration with the provider runtime;
                # it is passed alongside, not stored in parsed_info.
                match_result = await asyncio.to_thread(
                    self._run_matcher, {**parsed_info, "media_duration_ms": candidate.media_duration_ms}
                )
            # A held file is matched (so the proposal is pre-filled) but never
            # auto-assigned: the same forced-review path as a track-set guess.
            if hold_reason and not force_review_reason:
                force_review_reason = f"held for review: {hold_reason}"
            if rip_review_reason and not force_review_reason:
                force_review_reason = rip_review_reason
            # Matched on the folder title alone (no runtime check), so never auto-assigned.
            if (
                not force_review_reason
                and track_result is None
                # A declared extra is known to be one; there is no title guess to distrust.
                and rip_declaration is None
                and (match_result or {}).get("best_match")
                and AutoMatcherService.titled_by_folder_only(parsed_info)
            ):
                force_review_reason = "extra or later disc of a set: matched on the folder title, runtime not compared"
            best_match = match_result.get("best_match") if match_result else None
            has_best_match = isinstance(best_match, dict) and bool(best_match)
            if has_best_match and rip_declaration is not None:
                best_match.setdefault("score_breakdown", []).append({
                    "rule": "ripper_manifest",
                    "points": 0,
                    "note": (
                        f"declared when ripped (rip {str(rip_declaration.get('rip_id'))[:8]}, "
                        f"disc title {rip_declaration.get('title_index')})"
                    ),
                })
            ambiguous = bool(match_result.get("ambiguous")) if match_result else False

            # `confidence_score` is the *match* confidence only. How well the filename
            # parsed is a different number and lives in parsed_info["parse_quality"];
            # the two used to share this column, which made unmatched files look like
            # 85% matches in the review UI.
            parsed_info["parse_quality"] = self._calculate_confidence(parsed_info)
            best_match_dict: Dict[str, Any] = dict(best_match) if has_best_match and best_match else {}
            confidence_score: Optional[int] = None
            if has_best_match:
                confidence_score = best_match_dict.get("confidence_score")
                if confidence_score is None:
                    confidence_score = 0

            review_reason: Optional[str] = None
            if force_review_reason:
                review_reason = force_review_reason
            elif not has_best_match:
                status_value = (match_result or {}).get("status")
                if status_value == "no_title":
                    review_reason = "no title could be parsed from the filename or folders"
                elif status_value in ("matcher_unavailable", "matcher_failed"):
                    review_reason = f"metadata lookup unavailable ({status_value})"
                else:
                    review_reason = f"no metadata match for '{parsed_info.get('title') or ''}'"
            elif ambiguous:
                review_reason = "ambiguous match: " + (
                    next(
                        (e.get("note") for e in reversed(best_match_dict.get("score_breakdown") or [])
                         if e.get("rule") == "ambiguous"),
                        "runner-up candidate scored within the margin",
                    )
                    or ""
                )
            elif confidence_score is not None and confidence_score < self.auto_assign_threshold:
                review_reason = f"confidence {confidence_score} below threshold {self.auto_assign_threshold}"
            if review_reason:
                parsed_info["review_reason"] = review_reason
            else:
                parsed_info.pop("review_reason", None)
            if ambiguous:
                parsed_info["ambiguous_match"] = True
            else:
                parsed_info.pop("ambiguous_match", None)

            with self.lock:
                candidate.parsed_info = parsed_info
                candidate.confidence_score = confidence_score
                candidate.best_match = best_match
                candidate.match_candidates = (
                    match_result.get("candidates", []) if match_result else []
                )
                # The proposal depends on every item grouped with this one (main
                # feature versus special feature), so it is recomputed for the
                # whole group below and stored. Drop the one from the last run.
                candidate.proposed_path = None
                self._proposal_matches.pop(candidate.id, None)
                candidate.status = (
                    QUEUE_AUTO_ASSIGNED
                    if has_best_match
                    and not ambiguous
                    and not force_review_reason
                    and confidence_score is not None
                    and confidence_score >= self.auto_assign_threshold
                    else QUEUE_NEEDS_REVIEW
                )
                candidate.processed_at = time.time()

            # Classify before auto-assignment so assist mode can shape the path.
            if (
                has_best_match
                and self.ai_classifier is not None
                and self.ai_classifier.runs_automatically
            ):
                # The first file of a folder classifies the whole folder; its siblings reuse that answer
                # unless the folder has gained files since (a CPU decider takes seconds per folder).
                await self.refresh_ai_classification(candidate.id, force=False)

            if candidate.status == QUEUE_AUTO_ASSIGNED and self.assignment_orchestrator:
                assignment_result = await self._attempt_auto_assignment(candidate)
                with self.lock:
                    if assignment_result:
                        candidate.assignment_id = assignment_result.get("assignment_id")
                        candidate.proposed_path = self._extract_organized_path(assignment_result)
                        if assignment_result.get("organized"):
                            candidate.status = QUEUE_COMPLETED
                        organization_result = assignment_result.get("organization_result")
                        if organization_result and not organization_result.get("success"):
                            candidate.last_error = organization_result.get("error")

                if assignment_result and assignment_result.get("organized"):
                    await self._finalize_source_folder(candidate)

            await self._store_proposals_safely(
                stale_keys | self._item_proposal_keys(candidate),
                skip_persist={candidate.id},
            )
            await self._persist_queue_item(candidate)

            event_name = "proposal_generated" if candidate.best_match else "item_processed"
            await self._record_history_event(
                candidate,
                event_name,
                {
                    "duration_ms": int((time.time() - start_time) * 1000),
                },
            )

            return candidate
        except Exception as exc:
            with self.lock:
                candidate.status = QUEUE_FAILED
                candidate.last_error = str(exc)
                candidate.processed_at = time.time()

            await self._store_proposals_safely(
                stale_keys | self._item_proposal_keys(candidate),
                skip_persist={candidate.id},
            )
            await self._persist_queue_item(candidate)

            await self._record_history_event(
                candidate,
                "processing_failed",
                {
                    "error": str(exc),
                    "duration_ms": int((time.time() - start_time) * 1000),
                },
            )

            logger.error(
                "Ingress queue item processing failed",
                item_id=candidate.id,
                file_path=candidate.file_path,
                error=str(exc),
            )
            return candidate

    def get_retry_candidate_ids(
        self,
        now: Optional[float] = None,
        max_attempts: int = 3,
        min_seconds_since_attempt: float = 300.0,
    ) -> List[str]:
        """Return ids eligible for automatic retry; terminal statuses (completed, ignored) never retry."""
        reference = time.time() if now is None else now
        with self.lock:
            candidates: List[str] = []
            for item_id in self.item_order:
                item = self.items_by_id[item_id]
                if item.status in QUEUE_TERMINAL_STATUSES or item.status != QUEUE_FAILED:
                    continue
                if (item.attempts or 0) >= max_attempts:
                    continue
                if item.last_attempt is not None and reference - item.last_attempt <= min_seconds_since_attempt:
                    continue
                candidates.append(item.id)
            return candidates

    async def process_pending_items(self, max_items: int = 25) -> List[Dict[str, Any]]:
        """Process up to max_items pending queue items."""
        processed_items: List[Dict[str, Any]] = []

        limit = max(1, min(max_items, 500))
        for _ in range(limit):
            processed = await self.process_next_item()
            if processed is None:
                break
            processed_items.append(self._item_view(processed))

        return processed_items

    def _get_next_pending_item(self) -> Optional[IngressQueueItem]:
        pending_items = [
            self.items_by_id[item_id]
            for item_id in self.item_order
            if self.items_by_id[item_id].status == QUEUE_PENDING and item_id not in self._claimed_ids
        ]

        if not pending_items:
            return None

        pending_items.sort(key=lambda item: (-item.priority, item.queued_at))
        return pending_items[0]

    def _calculate_confidence(self, parsed_info: Dict[str, Any]) -> int:
        media_type = parsed_info.get("media_type")
        title = parsed_info.get("title") or ""

        score = 0
        if title:
            score += 35

        if media_type == "movie":
            score += 20
            if parsed_info.get("year") is not None:
                score += 25
        elif media_type == "episode":
            score += 25
            if parsed_info.get("season") is not None:
                score += 10
            if parsed_info.get("episode") is not None:
                score += 10

        if parsed_info.get("quality"):
            score += 5

        return max(0, min(score, 100))

    # ------------------------------------------------------------------
    # Disc track sets (MakeMKV B1_t00.mkv files of a TV disc)
    # ------------------------------------------------------------------

    _TRACK_SET_CACHE_MAX = 256

    _NON_YEAR_PAREN_GROUP = re.compile(r"\((?!\s*(?:19|20)\d{2})[^)]*\)")

    def _track_set_queries(
        self, file_path: str, ingress_path: str, parsed_info: Dict[str, Any]
    ) -> List[Tuple[str, Optional[int]]]:
        """Series titles to try for a track set, most specific first.

        "SpongeBob SquarePants (lost at sea) (1999-)" is tried as is, then
        without the volume name in parentheses, then as its parent folder.
        """
        folder = os.path.dirname(os.path.abspath(file_path))
        folder_name = os.path.basename(folder)
        year = self.parser._folder_year(folder_name) or parsed_info.get("year")
        names = [folder_name, self._NON_YEAR_PAREN_GROUP.sub(" ", folder_name)]
        parent = os.path.dirname(folder)
        root = os.path.abspath(ingress_path) if ingress_path else ""
        if root and parent != root and self._is_within_path(parent, root):
            names.append(os.path.basename(parent))
        queries: List[Tuple[str, Optional[int]]] = []
        seen: Set[str] = set()
        for name in names:
            title = self.parser._clean_folder_title(name)
            key = self.parser.normalize_title(title)
            if not key or key in seen or self.parser.is_generic_companion_label(title):
                continue
            if key in self.parser._generic_root_folders:
                continue
            seen.add(key)
            queries.append((title, self.parser._folder_year(name) or year))
        return queries

    def _track_set_files(self, candidate: IngressQueueItem) -> List[TrackFile]:
        """Every MakeMKV track file in the candidate's folder, with the durations known so far."""
        folder = os.path.dirname(os.path.abspath(candidate.file_path))
        paths: List[str] = []
        try:
            for name in os.listdir(folder):
                full_path = os.path.join(folder, name)
                if (
                    is_track_stem(os.path.splitext(name)[0])
                    and self._is_video_file_path(full_path)
                    and os.path.isfile(full_path)
                ):
                    paths.append(os.path.abspath(full_path))
        except OSError:
            paths = []
        with self.lock:
            queued = {
                os.path.abspath(item.file_path): item
                for item in self.items_by_id.values()
                if os.path.dirname(os.path.abspath(item.file_path)) == folder
                and is_track_stem(os.path.splitext(item.file_name)[0])
            }
        if not paths:
            paths = list(queued)
        own_path = os.path.abspath(candidate.file_path)
        if own_path not in paths:
            paths.append(own_path)

        tracks: List[TrackFile] = []
        for path in paths:
            item = candidate if path == own_path else queued.get(path)
            duration = item.media_duration_ms if item is not None else None
            if duration is None:
                duration = models._get_file_duration(path)
                if item is not None and duration is not None:
                    with self.lock:
                        if item.media_duration_ms is None:
                            item.media_duration_ms = duration
            tracks.append(TrackFile(
                file_path=path,
                stem=os.path.splitext(os.path.basename(path))[0],
                duration_ms=duration,
            ))
        return tracks

    def _match_track_set(
        self, candidate: IngressQueueItem, parsed_info: Dict[str, Any]
    ) -> Optional[Tuple[Dict[str, Any], Dict[str, Any], str]]:
        """Match result, track_mapping info and review reason for a disc track file.

        None when the file is not a MakeMKV track of a TV set; the caller then
        runs the normal matcher.
        """
        matcher = self.auto_matcher_service
        if not isinstance(matcher, AutoMatcherService):
            return None
        if not is_track_stem(os.path.splitext(candidate.file_name)[0]):
            return None
        if parsed_info.get("imdb_id") or parsed_info.get("tmdb_id"):
            return None  # the id-first lookup settles identity
        mapper = DiscTrackMapper(matcher)
        if not mapper.available():
            return None

        tracks = self._track_set_files(candidate)
        folder = os.path.dirname(os.path.abspath(candidate.file_path))
        key = (folder, tuple(sorted((t.stem, t.duration_ms) for t in tracks)))
        if key in self._track_set_cache:
            mapping = self._track_set_cache[key]
        else:
            try:
                mapping = mapper.map_set(
                    os.path.basename(folder),
                    self._track_set_queries(candidate.file_path, candidate.ingress_path, parsed_info),
                    tracks,
                )
            except Exception as exc:
                logger.warning("Disc track mapping failed", folder=folder, error=str(exc))
                return None
            if len(self._track_set_cache) >= self._TRACK_SET_CACHE_MAX:
                self._track_set_cache.clear()
            self._track_set_cache[key] = mapping
        if mapping is None:
            return None

        own = mapping.files.get(os.path.abspath(candidate.file_path)) or {}
        series = dict(mapping.series)
        breakdown = list(series.get("score_breakdown") or []) + [dict(e) for e in mapping.set_entries]
        file_note = own.get("note")
        info: Dict[str, Any] = {
            "mapped": mapping.mapped,
            "role": own.get("role"),
            "set_folder": os.path.basename(folder),
            "set_size": len(tracks),
            "series_title": series.get("title"),
            "series_tmdb_id": series.get("media_id"),
        }
        reason = mapping.review_reason + (f"; this file: {file_note}" if file_note else "")

        if mapping.mapped and own.get("role") == ROLE_EPISODE:
            breakdown.append({"rule": "track_episode", "points": 0, "note": file_note})
            runtime_entry = matcher._runtime_entry(
                candidate.media_duration_ms,
                int(round(own["runtime"])) if own.get("runtime") else None,
                episode=True,
            )
            if runtime_entry is not None:
                breakdown.append(runtime_entry)
            breakdown.append({
                "rule": "needs_confirmation",
                "points": 0,
                "note": "episode guessed from track order and durations; never auto-assigned",
            })
            best = dict(series)
            best.update({
                "season": own["season"],
                "episode": own["episode"],
                "episode_title": own.get("episode_title"),
                "score_breakdown": breakdown,
                "confidence_score": max(0, min(sum(int(e.get("points") or 0) for e in breakdown), 100)),
            })
            best["match_reason"] = matcher._format_reason(breakdown)
            info.update({"season": own["season"], "episode": own["episode"]})
            return (
                {"status": "success", "found": True, "candidates": [best], "best_match": best,
                 "ambiguous": False, "margin": None, "lookup": "track_set"},
                info,
                reason,
            )

        # Unmapped set, or a non-episode track of a mapped set: the series is
        # shown as a candidate but nothing is proposed.
        if file_note:
            breakdown.append({"rule": "track_role", "points": 0, "note": file_note})
        series["score_breakdown"] = breakdown
        series["match_reason"] = matcher._format_reason(breakdown)
        return (
            {"status": "success", "found": False, "candidates": [series], "best_match": None,
             "ambiguous": False, "margin": None, "lookup": "track_set"},
            info,
            reason,
        )

    def _run_matcher(self, parsed_info: Dict[str, Any]) -> Dict[str, Any]:
        if self.auto_matcher_service is None:
            return {"status": "matcher_unavailable", "candidates": [], "best_match": None}

        try:
            return self.auto_matcher_service.search_and_match(parsed_info)
        except Exception as exc:
            logger.error("Auto-matcher failed", error=str(exc))
            return {"status": "matcher_failed", "candidates": [], "best_match": None}

    @staticmethod
    def _infer_source_media_type(source_root: str) -> Optional[str]:
        """Infer whether a source root is likely a TV show based on its structure."""
        normalized_root = os.path.abspath(source_root).replace("\\", "/")
        if re.search(r"/Season\s+\d+(?:/|$)", normalized_root, re.IGNORECASE):
            return "episode"

        try:
            for name in os.listdir(source_root):
                full_path = os.path.join(source_root, name)
                if os.path.isdir(full_path) and re.match(r"^Season\s+\d+$", name, re.IGNORECASE):
                    return "episode"
        except OSError:
            return None

        return None
