"""
Change the type, name or place of an extra that is already in the library (``extra-type``).

The library files an extra in a Jellyfin extras folder of its type, under a
free name that Jellyfin shows as its title (see
``extras_taxonomy.extra_relative_dir``):

    Movies/<title folder>/featurettes/Making Of.mkv
    TV Shows/<series folder>/Season 01/deleted scenes/Deleted Scene 2.mkv
    TV Shows/<series folder>/behind the scenes/Cast Interviews.mkv

:func:`plan` works out where a file goes for a type, an optional name and, for
a show, the series level or a season: always inside the file's current title
folder. It takes extras named by the older suffix rule
(``Title (Year) N-scene.mkv``), extras already in a type folder,
``Special Feature N`` files, and an episode or unclassified file of a title
folder (a mis-filed extra). :func:`apply` moves the file and the sidecars
sharing its stem with :func:`services.canonical_rename.move_with_sidecars`
(recorded moves and folder creation, undone together from Activity; the
``media_files`` row keeps its id and gets its role / season from the new
path), then puts the new name in the ``<title>`` of a moved ``.nfo`` when that
title was the old name.
"""

from __future__ import annotations

import html
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple
from xml.sax.saxutils import escape

from services import extras_taxonomy, media_file_index, storage_paths
from services.canonical_rename import RenameRefused, find_sidecars, move_with_sidecars
from services.library_path_parser import ROLE_EXTRA, parse_library_relative
from utils.logging import logger

UNKNOWN_CATEGORY = "UNKNOWN_CATEGORY"
NOT_AN_EXTRA = "NOT_AN_EXTRA"
NOT_IN_LIBRARY = "NOT_IN_LIBRARY"
NOT_IN_TITLE_FOLDER = "NOT_IN_TITLE_FOLDER"
FILE_MISSING = "FILE_MISSING"
BAD_NAME = "BAD_NAME"
BAD_PLACE = "BAD_PLACE"
NOTHING_TO_CHANGE = "NOTHING_TO_CHANGE"
NAME_TAKEN = "NAME_TAKEN"
NO_FREE_NAME = "NO_FREE_NAME"

SCOPE_SEASON = "season"
SCOPE_SERIES = "series"

# Roles whose file can become an extra; a title's main file and its versions cannot.
_CHANGEABLE_ROLES = (ROLE_EXTRA, "episode", "other")
_MAX_NUMBER = 999
_TITLE_RE = re.compile(r"(<title>)(.*?)(</title>)", re.IGNORECASE | re.DOTALL)
_YEAR_RE = re.compile(r"\s*\(\d{4}\)")
_SPECIAL_FEATURE_RE = re.compile(r"^special\s+feature(?:\s+\d+)?$", re.IGNORECASE)


@dataclass
class ExtraTypePlan:
    row: Any
    category: str
    current_category: Optional[str]
    current_path: str
    target_path: str
    name: str = ""
    scope: Optional[str] = None
    season: Optional[int] = None
    sidecars: List[Tuple[str, str]] = field(default_factory=list)


def _is_default_name(stem: str, category: Optional[str]) -> bool:
    """A name the library gave by rule, so a new type gets a new default name: a suffix
    name, ``Special Feature N``, or the label of the current type (``Featurette 2``)."""
    if extras_taxonomy.split_suffixed_stem(stem) is not None or _SPECIAL_FEATURE_RE.match(stem.strip()):
        return True
    label = extras_taxonomy.CATEGORY_LABELS.get(category or "")
    return bool(label and re.fullmatch(rf"{re.escape(label)}(?: \d+)?", stem.strip(), re.IGNORECASE))


def _names_in(directory: str, skip_stem: Optional[str]) -> Dict[str, str]:
    """Lower-cased stem -> a file name in ``directory`` (all entries; ``skip_stem``'s own files left out)."""
    found: Dict[str, str] = {}
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return found
    for name in names:
        stem = os.path.splitext(name)[0]
        if skip_stem is not None and (name == skip_stem or name.startswith(skip_stem + ".")):
            continue
        found.setdefault(stem.lower(), name)
    return found


def _target_season(
    is_show: bool, scope: Optional[str], season: Optional[int], current_season: Optional[int]
) -> Optional[int]:
    if season is not None and (isinstance(season, bool) or not isinstance(season, int) or season < 0):
        raise RenameRefused(422, BAD_PLACE, "The season must be a whole number, 0 or more.")
    if scope not in (None, SCOPE_SEASON, SCOPE_SERIES):
        raise RenameRefused(422, BAD_PLACE, f"Unknown scope '{scope}': use 'season' or 'series'.")
    if not is_show:
        if scope == SCOPE_SEASON or season is not None:
            raise RenameRefused(422, BAD_PLACE, "A movie's extra has no season.")
        return None
    if scope == SCOPE_SERIES:
        return None
    chosen = season if season is not None else current_season
    if scope == SCOPE_SEASON and chosen is None:
        raise RenameRefused(422, BAD_PLACE, "Give the season this extra belongs to.")
    return chosen


async def plan(
    session: Any,
    row: Any,
    category: str,
    *,
    name: Optional[str] = None,
    scope: Optional[str] = None,
    season: Optional[int] = None,
) -> ExtraTypePlan:
    """Where the file goes, or :class:`RenameRefused` saying why it cannot go anywhere."""
    if category not in extras_taxonomy.CATEGORIES:
        raise RenameRefused(
            422, UNKNOWN_CATEGORY,
            f"Unknown extra type '{category}'. Use one of: {', '.join(extras_taxonomy.CATEGORIES)}.",
        )
    if row.role not in _CHANGEABLE_ROLES:
        raise RenameRefused(
            422, NOT_AN_EXTRA,
            "This is a title's main file (or another version of it), so it cannot be made an extra here.",
        )
    current_path = media_file_index.normalize_path(row.file_path)
    relative = storage_paths.to_library_relative(current_path)
    if not relative:
        raise RenameRefused(422, NOT_IN_LIBRARY, "This file is outside the library.")
    if row.is_available is False or not os.path.isfile(current_path):
        raise RenameRefused(409, FILE_MISSING, f"The file is not on disk at {current_path}.")

    parsed = parse_library_relative(relative)
    parts = relative.split("/")
    if parsed["media_type"] is None or parsed["title_folder"] is None or len(parts) < 3:
        raise RenameRefused(422, NOT_IN_TITLE_FOLDER, "This file is not inside a title folder.")
    is_show = parsed["media_type"] == "series"
    current_category = parsed["extra_category"] if parsed["role"] == ROLE_EXTRA else None
    target_season = _target_season(is_show, scope, season, parsed["season_number"])
    target_dir_rel = extras_taxonomy.extra_relative_dir("/".join(parts[:2]), category, target_season)
    target_dir = media_file_index.normalize_path(storage_paths.from_library_relative(target_dir_rel))

    current_dir, file_name = os.path.split(current_path)
    current_stem, extension = os.path.splitext(file_name)
    same_dir = os.path.normcase(os.path.normpath(target_dir)) == os.path.normcase(os.path.normpath(current_dir))
    taken = _names_in(target_dir, current_stem if same_dir else None)

    async def _holder(path: str) -> Optional[Any]:
        holder = await media_file_index.get_by_path(session, path)
        return holder if holder is not None and holder.id != row.id else None

    typed = name is not None and str(name).strip() != ""
    if typed:
        try:
            stem = extras_taxonomy.clean_extra_name(name, extension)
        except ValueError as exc:
            raise RenameRefused(422, BAD_NAME, f"{exc}.") from exc
        target_path = media_file_index.normalize_path(os.path.join(target_dir, stem + extension))
        clash = taken.get(stem.lower())
        if clash is None and await _holder(target_path) is not None:
            clash = stem + extension
        if clash is not None:
            raise RenameRefused(
                409, NAME_TAKEN,
                f"'{clash}' is already in {target_dir_rel}. Choose another name.",
            )
    else:
        if _is_default_name(current_stem, current_category):
            base = extras_taxonomy.default_extra_name(category)
        else:
            base = current_stem
        used: Set[str] = set(taken)
        for _ in range(_MAX_NUMBER):
            stem = extras_taxonomy.numbered_name(base, used)
            target_path = media_file_index.normalize_path(os.path.join(target_dir, stem + extension))
            if await _holder(target_path) is None:
                break
            used.add(stem.lower())
        else:
            raise RenameRefused(409, NO_FREE_NAME, "No free file name was found in that folder.")

    if target_path == current_path:
        raise RenameRefused(409, NOTHING_TO_CHANGE, "The file is already there under that name.")
    return ExtraTypePlan(
        row=row, category=category, current_category=current_category,
        current_path=current_path, target_path=target_path, name=stem,
        scope=(SCOPE_SEASON if target_season is not None else SCOPE_SERIES) if is_show else None,
        season=target_season,
        sidecars=find_sidecars(current_path, target_path),
    )


def _without_year(stem: str) -> str:
    return _YEAR_RE.sub("", stem).strip()


def retitle_nfo(nfo_path: str, old_stem: str, new_stem: str) -> bool:
    """Put the new name in the nfo's ``<title>`` when it holds the old one. True when the file changed.

    The disc ripper writes the title as the stem without its year
    (``Burn Notice 8-scene``). A title that is neither that nor the stem
    itself was written by someone and is left alone.
    """
    try:
        with open(nfo_path, "r", encoding="utf-8", newline="") as handle:
            text = handle.read()
    except (OSError, UnicodeDecodeError):
        return False
    match = _TITLE_RE.search(text)
    if not match:
        return False
    current = html.unescape(match.group(2)).strip()
    replacements = {old_stem: new_stem, _without_year(old_stem): _without_year(new_stem)}
    new_title = replacements.get(current)
    if new_title is None or new_title == current:
        return False
    updated = text[:match.start(2)] + escape(new_title) + text[match.end(2):]
    try:
        with open(nfo_path, "w", encoding="utf-8", newline="") as handle:
            handle.write(updated)
    except OSError as exc:
        logger.warning("Could not update the nfo title after an extra type change", path=nfo_path, error=str(exc))
        return False
    return True


async def _update_extra_rows(session: Any, file_id: str, category: str) -> None:
    """Keep ``assignment_extra_files.category`` in step with the file's folder."""
    from sqlalchemy import select
    from db.models import AssignmentExtraFile

    result = await session.execute(select(AssignmentExtraFile).where(AssignmentExtraFile.media_file_id == file_id))
    for extra in result.scalars().all():
        extra.category = category
        extra.source = "manual"


async def apply(session: Any, plan_obj: ExtraTypePlan, file_manager: Any) -> Dict[str, Any]:
    """Move the file and its sidecars. Returns ``{operations, sidecarErrors, row, nfoTitleUpdated}``."""
    for _src, dst in plan_obj.sidecars:
        if os.path.lexists(dst):
            raise RenameRefused(409, NAME_TAKEN, f"'{os.path.basename(dst)}' is already there. Choose another name.")
    old_stem = os.path.splitext(os.path.basename(plan_obj.current_path))[0]
    new_base = os.path.splitext(plan_obj.target_path)[0]
    retitled: List[str] = []

    def _retitle(_src: str, dst: str) -> None:
        base, extension = os.path.splitext(dst)
        if base == new_base and extension.lower() == ".nfo" and retitle_nfo(dst, old_stem, os.path.basename(new_base)):
            retitled.append(dst)

    outcome = await move_with_sidecars(
        session, plan_obj.row, plan_obj.current_path, plan_obj.target_path, plan_obj.sidecars, file_manager,
        on_moved=_retitle,
    )
    nfo_updated = bool(retitled)
    try:
        await _update_extra_rows(session, outcome["row"].id, plan_obj.category)
        await session.commit()
    except Exception as exc:  # pylint: disable=broad-except
        logger.warning("Could not update assignment_extra_files after an extra type change", error=str(exc))
    return {
        "operations": outcome["operations"],
        "sidecarErrors": outcome["sidecarErrors"],
        "row": outcome["row"],
        "nfoTitleUpdated": nfo_updated,
    }
