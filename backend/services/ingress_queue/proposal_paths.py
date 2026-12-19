"""
Proposed library paths for a group of queue items.

Decides main feature, Version N, Special Feature N and episode paths for items that
share a title or a source folder, reading the destination folders on disk.
"""

import os
import re
from collections import defaultdict
from typing import Any, Dict, List, Optional, Set, Tuple

from config.settings import settings
from services.disc_track_mapper import ROLE_EPISODE
from services import storage_paths
from services.path_builder import ROLE_MAIN, ROLE_SPECIAL, ROLE_VERSION, PathBuilder
from services.ingress_queue import models
from services.ingress_queue.models import (
    VALID_CLASSIFICATION_OVERRIDES,
)
from services.ingress_queue.base import QueueBase


class ProposalPathsMixin(QueueBase):
    """Proposed library paths for a group of items: main feature, Version N, Special Feature N, episodes."""

    @staticmethod
    def _folder_title(best_match: Dict[str, Any]) -> str:
        """Folder name exactly as the organizer creates it:
        ``Title (Year) [imdbid-ttNNNNNNN]``."""
        return PathBuilder.folder_name(
            best_match.get("title") or "Unknown",
            best_match.get("year"),
            best_match.get("imdb_id"),
        )

    @staticmethod
    def _carry_episode_end(match: Dict[str, Any], parsed_info: Dict[str, Any]) -> None:
        """Give ``match`` the last episode of a multi-episode file (in place).

        The matcher answers with one season/episode; the range a file covers
        is only in ``parsed_info`` (from its name or its rip record). Without
        it the proposed name would be the first episode's alone. The end is
        carried only when it belongs to the episode the match names.
        """
        if match.get("episode_end") is not None:
            return
        try:
            episode = int(match.get("episode"))
            end = int(parsed_info.get("episode_end"))
            if int(parsed_info.get("episode")) != episode:
                return
        except (TypeError, ValueError):
            return
        parsed_season, season = parsed_info.get("season"), match.get("season")
        if parsed_season is not None and season is not None and str(parsed_season) != str(season):
            return
        if end > episode:
            match["episode_end"] = end

    @staticmethod
    def _build_main_path(file_name: str, best_match: Dict[str, Any]) -> str:
        """Proposed path for the main feature file (or an episode)."""
        return PathBuilder.relative_path(PathBuilder.spec_from_match(best_match, file_name, ROLE_MAIN))

    @staticmethod
    def _build_version_path(file_name: str, best_match: Dict[str, Any], version_number: int) -> str:
        """Proposed path for an alternate version of an already-processed movie."""
        return PathBuilder.relative_path(
            PathBuilder.spec_from_match(best_match, file_name, ROLE_VERSION, version_number)
        )

    @staticmethod
    def _build_special_path(file_name: str, best_match: Dict[str, Any], number: int) -> str:
        """Proposed path for an extra / special-feature file. A show's extra keeps
        its own name in the season folder."""
        return PathBuilder.relative_path(
            PathBuilder.spec_from_match(best_match, file_name, ROLE_SPECIAL, number)
        )

    def _scan_movie_folder_state(
        self,
        best_match: Dict[str, Any],
    ) -> Tuple[bool, int, Optional[float], int]:
        """Scan the movie's Jellyfin folder on disk.

        Returns (main_exists, next_special_number, main_duration_ms, next_version_number).
        """
        media_type = (best_match.get("media_type") or "movie").lower()
        folder = self._folder_title(best_match)
        subfolder = {
            "documentary": settings.folder_documentaries,
            "live_performance": settings.folder_live_performances,
        }.get(media_type, settings.folder_movies)
        dest_dir = os.path.join(storage_paths.library_root(), subfolder, folder)
        main_exists = False
        main_duration_ms: Optional[float] = None
        highest_special_number = 0
        highest_version_number = 1  # versions start at 2
        folder_lower = folder.lower()
        video_extensions = {ext.lower() for ext in settings.supported_video_extensions}

        if os.path.isdir(dest_dir):
            try:
                for name in os.listdir(dest_dir):
                    full_path = os.path.join(dest_dir, name)
                    if not os.path.isfile(full_path):
                        continue
                    stem, ext = os.path.splitext(name)
                    if ext.lower() not in video_extensions:
                        continue
                    if stem.lower() == folder_lower:
                        main_exists = True
                        main_duration_ms = models._get_file_duration(full_path)
                    special_m = re.match(r"^Special Feature\s+(\d+)$", stem, re.IGNORECASE)
                    if special_m:
                        highest_special_number = max(
                            highest_special_number, int(special_m.group(1))
                        )
                    version_m = re.match(
                        rf"^{re.escape(folder_lower)}\s+-\s+Version\s+(\d+)$",
                        stem.lower(),
                    )
                    if version_m:
                        highest_version_number = max(
                            highest_version_number, int(version_m.group(1))
                        )
            except OSError:
                pass

        return (
            main_exists,
            highest_special_number + 1,
            main_duration_ms,
            highest_version_number + 1,
        )

    def _enrich_proposed_paths(self, items: List[Dict[str, Any]]) -> None:
        """
        Assign proposed_path for each item dict in-place.

        Within each group of items that share the same best_match title+year,
        the file with the longest media duration is considered the main feature.
        If an identically-titled movie already exists on disk:
          - Files with duration >= threshold * existing_duration → Version N
          - Shorter files → Special Feature N
        If no main feature exists yet, the longest file becomes the main feature
        and all others become Special Features (ordered by duration descending).

        Episodes without a known episode number get sequential "Unknown Episode N"
        labels so they are never left without an organised path.

        An item that cannot be resolved keeps ``proposed_path`` None: it has no
        destination, stays where it is in its source folder and waits for a
        match. It is never renamed or moved into a holding folder.

        This reads the destination folders on the NAS. Call it from a proposal
        refresh or right before organizing, never from a read endpoint.
        """
        groups: Dict[Tuple[str, Any], List[int]] = defaultdict(list)
        source_root_groups: Dict[str, List[int]] = defaultdict(list)
        # (main_exists, next_special_num, main_duration_ms, next_version_num)
        movie_folder_state_cache: Dict[str, Tuple[bool, int, Optional[float], int]] = {}
        unknown_episode_state_cache: Dict[str, int] = {}  # cache_key -> next_unknown_N

        def _subfolder_for(media_type: str) -> str:
            return {
                "documentary": settings.folder_documentaries,
                "live_performance": settings.folder_live_performances,
            }.get(media_type, settings.folder_movies)

        def _movie_folder_state(
            best_match: Dict[str, Any],
        ) -> Tuple[bool, int, Optional[float], int]:
            """Return (main_exists, next_special_number, main_duration_ms, next_version_number)."""
            media_type = (best_match.get("media_type") or "movie").lower()
            if media_type in ("episode", "series"):
                return False, 1, None, 2

            cache_key = self._folder_title(best_match).lower()
            if cache_key not in movie_folder_state_cache:
                movie_folder_state_cache[cache_key] = self._scan_movie_folder_state(best_match)
            return movie_folder_state_cache[cache_key]

        def _unknown_episode_state(best_match: Dict[str, Any]) -> int:
            """Return the next available unknown-episode number for this series/season."""
            folder = self._folder_title(best_match)
            season = best_match.get("season")
            season_str = f"Season {int(season):02d}" if season is not None else "Season 00"
            cache_key = f"{folder.lower()}:{season_str}"
            if cache_key in unknown_episode_state_cache:
                val = unknown_episode_state_cache[cache_key]
                unknown_episode_state_cache[cache_key] = val + 1
                return val
            dest_dir = os.path.join(
                storage_paths.library_root(), settings.folder_tv_shows, folder, season_str
            )
            highest = 0
            if os.path.isdir(dest_dir):
                try:
                    for name in os.listdir(dest_dir):
                        m = re.search(r"Unknown Episode\s+(\d+)", name, re.IGNORECASE)
                        if m:
                            highest = max(highest, int(m.group(1)))
                except OSError:
                    pass
            unknown_episode_state_cache[cache_key] = highest + 2
            return highest + 1

        def _source_root_key(item: Dict[str, Any]) -> str:
            return self._source_root_for(item.get("file_path"), item.get("ingress_path"))

        def _looks_like_companion_item(item: Dict[str, Any]) -> bool:
            parsed_info = item.get("parsed_info") or {}
            best_match = item.get("best_match") or {}
            file_name = str(item.get("file_name") or "")
            parent_name = os.path.basename(os.path.dirname(str(item.get("file_path") or "")))
            stem = os.path.splitext(file_name)[0].strip()

            return (
                bool(parsed_info.get("is_companion"))
                or parsed_info.get("classification_hint") == "special_feature"
                or self.parser.is_generic_companion_label(parsed_info.get("title") or "")
                or self.parser.is_generic_companion_label(best_match.get("title") or "")
                or self.parser.is_generic_companion_label(parent_name)
                or bool(re.match(r"^[A-Za-z]\d+[_-]t\d+$", stem))
            )

        def _is_mapped_track(item: Dict[str, Any]) -> bool:
            # A disc track mapped to an episode has its own episode proposal; it
            # neither anchors nor inherits a companion match.
            mapping = (item.get("parsed_info") or {}).get("track_mapping") or {}
            return bool(mapping.get("mapped")) and mapping.get("role") == ROLE_EPISODE

        def _classification_override(item: Dict[str, Any]) -> Optional[str]:
            override = (
                item.get("classification_override")
                or (item.get("parsed_info") or {}).get("classification_override")
            )
            if not override:
                # A manual override always wins; otherwise, in assist mode, a
                # confident AI decision acts like one.
                if self.ai_classifier is not None and self.ai_classifier.drives_decisions:
                    return self.ai_classifier.confident_label(
                        (item.get("parsed_info") or {}).get("ai_classification")
                    )
                return None
            normalized = str(override).strip().lower()
            return normalized if normalized in VALID_CLASSIFICATION_OVERRIDES else None

        # Items that came in with a path: organized already, or being organized
        # right now. Their path and match are never rewritten here.
        resolved: Set[int] = set()

        for i, item in enumerate(items):
            if item.get("proposed_path"):
                # Preserve already-resolved destination paths captured from
                # successful organization operations. A matched one still
                # anchors the companion files waiting in its source folder.
                resolved.add(i)
                if isinstance(item.get("best_match"), dict) and item.get("best_match"):
                    source_root = _source_root_key(item)
                    if source_root:
                        source_root_groups[source_root].append(i)
                continue

            source_root = _source_root_key(item)
            if source_root:
                source_root_groups[source_root].append(i)

            title_key = self._proposal_title_key(item)
            if title_key is not None:
                groups[title_key].append(i)
            else:
                items[i]["proposed_path"] = None

        # Special Feature N and Version N are numbered per destination folder,
        # by one counter shared by the title-group pass and the companion pass
        # below. Each used to start from what the folder holds on disk, so two
        # files proposed in one refresh could get the same number. The counter
        # starts after the highest number on disk and after any number a final
        # item (organized, or being organized) already holds.
        def _folder_key(best_match: Dict[str, Any]) -> Tuple[str, str]:
            media_type = (best_match.get("media_type") or "movie").lower()
            return (_subfolder_for(media_type), self._folder_title(best_match).lower())

        reserved_numbers: Dict[Tuple[str, Tuple[str, str]], int] = defaultdict(int)
        for i in resolved:
            match = items[i].get("best_match")
            path = items[i].get("proposed_path")
            if not isinstance(match, dict) or not match or not path:
                continue
            if (match.get("media_type") or "movie").lower() in ("episode", "series"):
                continue
            key = _folder_key(match)
            stem = os.path.splitext(os.path.basename(str(path).replace("\\", "/")))[0]
            special_m = re.match(r"^Special Feature\s+(\d+)$", stem, re.IGNORECASE)
            version_m = re.search(r"\s+-\s+Version\s+(\d+)$", stem, re.IGNORECASE)
            if special_m:
                slot = ("special", key)
                reserved_numbers[slot] = max(reserved_numbers[slot], int(special_m.group(1)))
            elif version_m:
                slot = ("version", key)
                reserved_numbers[slot] = max(reserved_numbers[slot], int(version_m.group(1)))

        next_numbers: Dict[Tuple[str, Tuple[str, str]], int] = {}
        # index -> folder key of the Special Feature slot it was given
        special_slot_of: Dict[int, Tuple[str, str]] = {}

        def _take_number(kind: str, best_match: Dict[str, Any]) -> int:
            slot = (kind, _folder_key(best_match))
            if slot not in next_numbers:
                _, disk_special, _, disk_version = _movie_folder_state(best_match)
                disk_next = disk_special if kind == "special" else disk_version
                next_numbers[slot] = max(disk_next, reserved_numbers[slot] + 1)
            number = next_numbers[slot]
            next_numbers[slot] = number + 1
            return number

        def _propose_special(idx: int, best_match: Dict[str, Any]) -> None:
            items[idx]["proposed_path"] = self._build_special_path(
                items[idx].get("file_name") or "", best_match, _take_number("special", best_match)
            )
            special_slot_of[idx] = _folder_key(best_match)

        def _propose_version(idx: int, best_match: Dict[str, Any]) -> None:
            items[idx]["proposed_path"] = self._build_version_path(
                items[idx].get("file_name") or "", best_match, _take_number("version", best_match)
            )

        for indices in groups.values():
            sample_match = items[indices[0]].get("best_match") or {}
            media_type = (sample_match.get("media_type") or "movie").lower()

            # ── Episode handling ──────────────────────────────────────────────
            if media_type in ("episode", "series"):
                for idx in indices:
                    ep_match = dict(items[idx].get("best_match") or {})
                    parsed_info = items[idx].get("parsed_info") or {}
                    override = _classification_override(items[idx])

                    if ep_match.get("season") is None and parsed_info.get("season") is not None:
                        ep_match["season"] = parsed_info.get("season")
                    if ep_match.get("episode") is None and parsed_info.get("episode") is not None:
                        ep_match["episode"] = parsed_info.get("episode")
                    if ep_match.get("episode_title") is None and parsed_info.get("episode_title"):
                        ep_match["episode_title"] = parsed_info.get("episode_title")
                    self._carry_episode_end(ep_match, parsed_info)

                    items[idx]["best_match"] = ep_match
                    if override == "special_feature":
                        # A show's extra keeps its own name; no number is used.
                        items[idx]["proposed_path"] = self._build_special_path(
                            items[idx]["file_name"], ep_match, 1
                        )
                    elif ep_match.get("episode") is not None:
                        items[idx]["proposed_path"] = self._build_main_path(
                            items[idx]["file_name"], ep_match
                        )
                    else:
                        unknown_n = _unknown_episode_state(ep_match)
                        enriched = dict(ep_match)
                        enriched["unknown_episode_number"] = unknown_n
                        items[idx]["best_match"] = enriched
                        items[idx]["proposed_path"] = self._build_main_path(
                            items[idx]["file_name"], enriched
                        )
                continue

            # ── Movie / documentary / live_performance handling ───────────────
            main_exists, _, main_duration_ms, _ = _movie_folder_state(sample_match)
            threshold = settings.movie_version_duration_threshold

            ordered = sorted(
                indices,
                key=lambda i: items[i].get("media_duration_ms") or 0,
                reverse=True,
            )

            forced_main = [idx for idx in ordered if _classification_override(items[idx]) == "main_feature"]
            forced_special = [idx for idx in ordered if _classification_override(items[idx]) == "special_feature"]
            forced_version = [idx for idx in ordered if _classification_override(items[idx]) == "alternate_version"]

            if main_exists:
                for idx in ordered:
                    override = _classification_override(items[idx])
                    item_duration = items[idx].get("media_duration_ms") or 0
                    # When duration metadata is unavailable, prefer keeping the
                    # duplicate as an alternate version rather than collapsing it
                    # into a special feature or risking an overwrite.
                    is_version = (
                        override == "alternate_version"
                        or (
                            override != "special_feature"
                            and (
                                main_duration_ms is None
                                or item_duration <= 0
                                or item_duration >= threshold * main_duration_ms
                            )
                        )
                    )
                    if is_version:
                        _propose_version(idx, items[idx]["best_match"])
                    else:
                        _propose_special(idx, items[idx]["best_match"])
                continue

            remaining = [
                idx for idx in ordered
                if idx not in forced_special and idx not in forced_version
            ]
            main_idx = forced_main[0] if forced_main else (remaining[0] if remaining else None)

            for idx in forced_special:
                _propose_special(idx, items[idx]["best_match"])

            for idx in forced_version:
                _propose_version(idx, items[idx]["best_match"])

            if main_idx is not None:
                items[main_idx]["proposed_path"] = self._build_main_path(
                    items[main_idx]["file_name"], items[main_idx]["best_match"]
                )

            auto_others = [
                idx for idx in remaining
                if idx != main_idx
            ]
            # A second full-length cut on the same disc (theatrical + extended) is another version of the
            # film, not a bonus feature: the same runtime rule as above, measured against the chosen main.
            # On 364 library movies this took discs with several cuts from 0% to 87% fully right
            # (docs/guides/LOCAL_DECIDER.md). Unknown durations stay special, as before.
            chosen_main_ms = (items[main_idx].get("media_duration_ms") or 0) if main_idx is not None else 0
            for idx in auto_others:
                item_duration = items[idx].get("media_duration_ms") or 0
                if chosen_main_ms > 0 and item_duration > 0 and item_duration >= threshold * chosen_main_ms:
                    _propose_version(idx, items[idx]["best_match"])
                else:
                    _propose_special(idx, items[idx]["best_match"])

        # Fallback: companion files from the same source root should inherit the
        # matched movie/show anchor instead of being matched to generic titles like
        # "Extras" or "Special Features".
        for source_indices in source_root_groups.values():
            matched = [
                i
                for i in source_indices
                if items[i].get("proposed_path") and isinstance(items[i].get("best_match"), dict)
            ]
            if not matched:
                continue

            anchor_candidates = [
                i for i in matched if not _looks_like_companion_item(items[i]) and not _is_mapped_track(items[i])
            ]
            if not anchor_candidates:
                continue

            anchor_idx = max(anchor_candidates, key=lambda i: items[i].get("media_duration_ms") or 0)
            anchor_match = dict(items[anchor_idx].get("best_match") or {})
            if not anchor_match:
                continue

            # Files explicitly classified as the feature or another cut of it
            # (manually, or by the AI in assist mode) keep the path the title
            # group gave them instead of being swept into special features.
            companion_indices = [
                i for i in source_indices
                if i != anchor_idx and i not in resolved and _looks_like_companion_item(items[i])
                and not _is_mapped_track(items[i])
                and _classification_override(items[i]) not in ("main_feature", "alternate_version")
            ]

            anchor_key = _folder_key(anchor_match)
            for idx in sorted(
                companion_indices,
                key=lambda i: items[i].get("media_duration_ms") or 0,
                reverse=True,
            ):
                if special_slot_of.get(idx) == anchor_key:
                    # Already numbered in the anchor's folder by its title group.
                    continue
                inherited_match = dict(anchor_match)
                parsed_info = items[idx].get("parsed_info") or {}
                if inherited_match.get("media_type") in ("episode", "series"):
                    if parsed_info.get("season") is not None:
                        inherited_match["season"] = parsed_info.get("season")
                    else:
                        inherited_match.pop("season", None)
                    if parsed_info.get("episode") is not None:
                        inherited_match["episode"] = parsed_info.get("episode")
                    else:
                        inherited_match.pop("episode", None)
                    inherited_match.pop("episode_end", None)
                    self._carry_episode_end(inherited_match, parsed_info)
                    if parsed_info.get("episode_title"):
                        inherited_match["episode_title"] = parsed_info.get("episode_title")
                    else:
                        inherited_match.pop("episode_title", None)

                inherited_match["inferred_from_source_root"] = True
                items[idx]["best_match"] = inherited_match
                _propose_special(idx, inherited_match)

        self._place_extras_in_type_folders(items, resolved)

    @staticmethod
    def _place_extras_in_type_folders(items: List[Dict[str, Any]], resolved: Set[int]) -> None:
        """File an extra with a known type in its Jellyfin extras folder, under its own name.

        Applies to items proposed as a special feature whose parsed_info carries
        ``extras_category`` (a ripped extra). The title folder the proposal chose is kept; the
        file goes to ``<title folder>/<extras folder>/<name>.ext`` (a show's season-level extra to
        ``<series folder>/<season folder>/<extras folder>/<name>.ext``, see
        ``extras_taxonomy.extra_relative_dir``). ``<name>`` is ``extras_name``, else the type's
        label; it is numbered (``Featurette 2``) against the names on disk in that folder and the
        ones other items of this pass were given, in disc order.
        """
        from services import extras_taxonomy

        taken: Dict[str, Set[str]] = {}

        def _taken_in(directory: str) -> Set[str]:
            key = directory.lower()
            if key not in taken:
                stems: Set[str] = set()
                try:
                    absolute = PathBuilder.absolute(storage_paths.library_root(), directory)
                    stems = {os.path.splitext(name)[0].lower() for name in os.listdir(absolute)}
                except OSError:
                    pass
                taken[key] = stems
            return taken[key]

        def _split(path: Any) -> Tuple[str, str]:
            directory, _, name = str(path).replace(chr(92), "/").rpartition("/")
            return directory, name

        def _int(value: Any) -> Optional[int]:
            try:
                return None if value is None or isinstance(value, bool) else int(value)
            except (TypeError, ValueError):
                return None

        for i in resolved:
            path = items[i].get("proposed_path")
            if path:
                directory, name = _split(path)
                _taken_in(directory).add(os.path.splitext(name)[0].lower())

        def _disc_order(i: int) -> Tuple[Any, ...]:
            rip = (items[i].get("parsed_info") or {}).get("rip")
            rip = rip if isinstance(rip, dict) else {}
            index = rip.get("title_index")
            return (
                str(rip.get("rip_id") or ""),
                index if isinstance(index, int) else 1 << 30,
                str(items[i].get("file_name") or "").lower(),
            )

        pending = [i for i in range(len(items)) if i not in resolved]
        for idx in sorted(pending, key=_disc_order):
            item = items[idx]
            parsed_info = item.get("parsed_info") or {}
            category = parsed_info.get("extras_category")
            match = item.get("best_match")
            path = item.get("proposed_path")
            if category not in extras_taxonomy.CATEGORY_TO_FOLDER or not path or not isinstance(match, dict):
                continue
            override = item.get("classification_override") or parsed_info.get("classification_override")
            if override != "special_feature":
                continue
            parts = str(path).replace(chr(92), "/").split("/")
            if len(parts) < 3:
                continue
            title_dir = "/".join(parts[:2])
            season: Optional[int] = None
            if PathBuilder.normalize_media_type(match.get("media_type")) == "episode":
                season = _int(parsed_info.get("season"))
                if season is None:
                    season = _int(match.get("season"))
                if parsed_info.get("extras_scope") == "series":
                    season = None
            directory = extras_taxonomy.extra_relative_dir(title_dir, category, season)
            extension = os.path.splitext(parts[-1])[1] or os.path.splitext(str(item.get("file_name") or ""))[1]
            base = parsed_info.get("extras_name") or extras_taxonomy.default_extra_name(category)
            used = _taken_in(directory)
            stem = extras_taxonomy.numbered_name(base, used)
            used.add(stem.lower())
            item["proposed_path"] = f"{directory}/{stem}{extension}"
