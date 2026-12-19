"""Find copies of an episode that are already in the library.

The rip review shows them as a warning: confirming a re-ripped episode does not replace the
file that is there, it files a second one beside it (``PathBuilder.unique_path``).
"""

import os
import re
from typing import Dict, List, Optional, Set

from services import storage_paths
from services.file_organization_service import FileOrganizationService
from services.path_builder import PathBuilder

# S01E03, s1e3, S01E07E08, S01E07-E08, S01E07-08
_EPISODE_TOKEN = re.compile(r"(?<![A-Za-z0-9])S(\d{1,2})E(\d{1,3})(?:-?E?(\d{1,3}))?(?!\d)", re.IGNORECASE)


def episodes_in_name(file_name: str) -> Dict[int, Set[int]]:
    """The episodes a file name claims, by season: ``{1: {7, 8}}`` for ``... S01E07E08 ...``."""
    found: Dict[int, Set[int]] = {}
    for match in _EPISODE_TOKEN.finditer(file_name or ""):
        season, first = int(match.group(1)), int(match.group(2))
        last = int(match.group(3)) if match.group(3) else first
        if last < first or last - first > 50:
            last = first
        found.setdefault(season, set()).update(range(first, last + 1))
    return found


def _video_files(folder: str, listings: Dict[str, List[str]]) -> List[str]:
    if folder not in listings:
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            names = []
        listings[folder] = [
            name for name in names
            if os.path.splitext(name)[1].lower() in FileOrganizationService.VIDEO_EXTENSIONS
        ]
    return listings[folder]


def existing_copies(
    proposed_path: Optional[str],
    season: Optional[int],
    episode: Optional[int],
    episode_end: Optional[int] = None,
    own_path: Optional[str] = None,
    listings: Optional[Dict[str, List[str]]] = None,
) -> List[str]:
    """Library-relative paths of the video files, in the folder ``proposed_path`` is filed in,
    that hold any of the episodes ``episode``..``episode_end`` of ``season``.

    A file sitting exactly at ``proposed_path`` counts whatever its name says. ``own_path`` (the
    title under review) never counts. ``listings`` caches folder listings across calls.
    """
    if not proposed_path or season is None or episode is None:
        return []
    root = storage_paths.library_root()
    absolute = PathBuilder.absolute(root, str(proposed_path).replace("\\", "/"))
    folder, target = os.path.split(absolute)
    wanted = set(range(episode, max(episode, episode_end or episode) + 1))
    own = os.path.normcase(os.path.abspath(own_path)) if own_path else None

    copies: List[str] = []
    for name in _video_files(folder, listings if listings is not None else {}):
        path = os.path.join(folder, name)
        if own is not None and os.path.normcase(os.path.abspath(path)) == own:
            continue
        same_place = os.path.normcase(name) == os.path.normcase(target)
        if same_place or episodes_in_name(name).get(season, set()) & wanted:
            copies.append(storage_paths.to_library_relative(path, root) or path.replace("\\", "/"))
    return copies
