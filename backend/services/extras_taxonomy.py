"""
Shared taxonomy for non-main-feature ("extras") media files: deleted scenes,
trailers, behind-the-scenes footage, etc.

This is the single source of truth for extras classification, replacing three
independent copies that previously existed (jellyfin_movie_organizer.py,
jellyfin_show_organizer.py, library_compliance_service.py) and disagreed with
each other in places. It provides two related but distinct vocabularies:

- CATEGORY: a stable slug (e.g. "deleted_scene") stored in
  AssignmentExtraFile.category and used by the API/review UI.
- FOLDER: the on-disk Jellyfin extras subfolder name (e.g. "deleted scenes")
  that files actually get moved into.

`CATEGORY_TO_FOLDER` / `FOLDER_TO_CATEGORY` translate between the two.
"""

import re
from typing import Any, Dict, Iterable, Optional, Set

# Canonical category slugs, in the order they should be offered in review UIs.
CATEGORIES = [
    "behind_the_scenes",
    "deleted_scene",
    "interview",
    "featurette",
    "trailer",
    "scene",
    "sample",
    "short",
    "clip",
    "blooper",
    "other",
]

CATEGORY_TO_FOLDER: Dict[str, str] = {
    "behind_the_scenes": "behind the scenes",
    "deleted_scene": "deleted scenes",
    "interview": "interviews",
    "featurette": "featurettes",
    "trailer": "trailers",
    "scene": "scenes",
    "sample": "samples",
    "short": "shorts",
    "clip": "clips",
    # Jellyfin has no bloopers folder (nor suffix): a gag reel there would be
    # read as an episode. It is filed with the other extras Jellyfin knows.
    "blooper": "other",
    "other": "other",
}

# What a person reads for each category, and the default file name of an extra of that
# type in its folder ("Deleted Scene", "Deleted Scene 2", ...).
CATEGORY_LABELS: Dict[str, str] = {
    "behind_the_scenes": "Behind the Scenes",
    "deleted_scene": "Deleted Scene",
    "interview": "Interview",
    "featurette": "Featurette",
    "trailer": "Trailer",
    "scene": "Scene",
    "sample": "Sample",
    "short": "Short",
    "clip": "Clip",
    "blooper": "Blooper",
    "other": "Other",
}

# "other" maps back to "other", not "blooper" (later entries win). A "bloopers" folder or a
# "-blooper" name (the disc ripper still names gag reels that way in ingest) reads as a blooper.
FOLDER_TO_CATEGORY: Dict[str, str] = {
    **{v: k for k, v in CATEGORY_TO_FOLDER.items()},
    "bloopers": "blooper",
}

# The Jellyfin filename suffix of each category ("Title (Year)-trailer.mkv"). Every suffix here
# must be one Jellyfin reads as an extra (Emby.Naming NamingOptions: trailer, sample, scene, clip,
# interview, behindthescenes, deleted, deletedscene, featurette, short, extra, other); any other
# file in a season folder is taken for an episode.
CATEGORY_TO_SUFFIX: Dict[str, str] = {
    "behind_the_scenes": "behindthescenes",
    "deleted_scene": "deletedscene",
    "interview": "interview",
    "featurette": "featurette",
    "trailer": "trailer",
    "scene": "scene",
    "sample": "sample",
    "short": "short",
    "clip": "clip",
    "blooper": "other",
    "other": "other",
}

# The extra types Jellyfin recognises by file-name suffix.
JELLYFIN_EXTRA_SUFFIXES = frozenset({
    "trailer", "sample", "scene", "clip", "interview", "behindthescenes",
    "deleted", "deletedscene", "featurette", "short", "extra", "other",
})


def extra_file_name(base: str, category: str, extension: str, taken: Iterable[str] = ()) -> str:
    """The file name of an extra of ``category`` for the title ``base`` ("Title (Year)").

    The first of a kind is ``Title (Year)-scene.mkv``, later ones ``Title (Year) 2-scene.mkv``,
    ``Title (Year) 3-scene.mkv``: the first number whose name is not in ``taken`` (compared
    without case). Raises ValueError for an unknown category.
    """
    suffix = CATEGORY_TO_SUFFIX.get(category)
    if suffix is None:
        raise ValueError(f"Unknown extras category: {category}")
    ext = extension or ""
    if ext and not ext.startswith("."):
        ext = f".{ext}"
    used = {str(name).lower() for name in taken}
    number = 1
    while True:
        name = f"{base}-{suffix}{ext}" if number == 1 else f"{base} {number}-{suffix}{ext}"
        if name.lower() not in used:
            return name
        number += 1

# Additional Jellyfin-recognized extras folders that this taxonomy doesn't
# assign a review category to (no corresponding CATEGORY slug), but that
# _classify_extra_from_stem/EXTRA_FOLDERS still need to recognize as valid
# "this is an extras folder" names for the movie/show organizers and the
# compliance scanner.
_UNCATEGORIZED_EXTRA_FOLDERS = {"extras", "theme-music", "backdrops"}

# All valid on-disk extras folder names (used by library_compliance_service's
# membership check).
EXTRA_FOLDER_NAMES: Set[str] = set(CATEGORY_TO_FOLDER.values()) | _UNCATEGORIZED_EXTRA_FOLDERS

# Friendly-name-variant -> canonical folder name. Includes singular/plural,
# no-space forms, so a literal folder name found on disk (however it was
# spelled) normalizes to one canonical folder name.
EXTRA_FOLDERS: Dict[str, str] = {
    "behind the scenes": "behind the scenes",
    "behindthescenes": "behind the scenes",
    "deleted scenes": "deleted scenes",
    "deletedscenes": "deleted scenes",
    "interviews": "interviews",
    "interview": "interviews",
    "scenes": "scenes",
    "scene": "scenes",
    "samples": "samples",
    "sample": "samples",
    "shorts": "shorts",
    "short": "shorts",
    "featurettes": "featurettes",
    "featurette": "featurettes",
    "clips": "clips",
    "clip": "clips",
    "other": "other",
    "extras": "extras",
    "extra": "extras",
    "trailers": "trailers",
    "trailer": "trailers",
    "theme-music": "theme-music",
    "thememusic": "theme-music",
    "backdrops": "backdrops",
    "backdrop": "backdrops",
    "bloopers": "bloopers",
    "blooper": "bloopers",
    "gag reel": "bloopers",
    "gagreel": "bloopers",
}

# Filename-suffix token (e.g. "-trailer.mkv") -> canonical folder name.
EXTRA_SUFFIX_TO_FOLDER: Dict[str, str] = {
    "trailer": "trailers",
    "sample": "samples",
    "scene": "scenes",
    "clip": "clips",
    "interview": "interviews",
    "behindthescenes": "behind the scenes",
    "deleted": "deleted scenes",
    "deletedscene": "deleted scenes",
    "featurette": "featurettes",
    "short": "shorts",
    "other": "other",
    "extra": "extras",
    "blooper": "bloopers",
    "gagreel": "bloopers",
}

_SUFFIX_TOKEN_RE = re.compile(
    r"(?:[ ._-]|^)(trailer|sample|scene|clip|interview|behindthescenes|"
    r"deletedscene|deleted|featurette|short|other|extra|blooper|gagreel)$"
)


def classify_extra_from_stem(stem: str) -> Optional[str]:
    """
    Infer the canonical on-disk FOLDER name for an extra file from its
    filename stem (no extension), or None if no pattern matches.
    """
    lowered = stem.strip().lower()
    if lowered in EXTRA_FOLDERS:
        return EXTRA_FOLDERS[lowered]

    tokenized = re.sub(r"[\s._-]+", " ", lowered).strip()
    if tokenized in EXTRA_FOLDERS:
        return EXTRA_FOLDERS[tokenized]

    if lowered.endswith(" trailer"):
        return "trailers"
    if lowered.endswith(" sample"):
        return "samples"

    m = _SUFFIX_TOKEN_RE.search(lowered)
    if m:
        return EXTRA_SUFFIX_TO_FOLDER.get(m.group(1))

    return None


def classify_extra_category_from_stem(stem: str) -> Optional[str]:
    """
    Infer the CATEGORY slug (for AssignmentExtraFile.category / the review UI)
    for an extra file from its filename stem. Returns None both when no
    pattern matches and when a pattern matches an uncategorized folder (e.g.
    "extras", "theme-music") — those still need manual review either way.
    """
    folder = classify_extra_from_stem(stem)
    if folder is None:
        return None
    return FOLDER_TO_CATEGORY.get(folder)


def folder_for_category(category: str) -> Optional[str]:
    """Canonical on-disk folder name for a category slug, or None if unknown."""
    return CATEGORY_TO_FOLDER.get(category)


# ---------------------------------------------------------------------------
# Extras named by suffix (the disc ripper's naming)
# ---------------------------------------------------------------------------
# First file of a type: "Title (Year)-<suffix>.mkv"; later ones
# "Title (Year) N-<suffix>.mkv", N from 2. The suffixes are CATEGORY_TO_SUFFIX above.

_SUFFIXED_STEM_RE = re.compile(
    r"^(?P<base>.+)-(?P<suffix>" + "|".join(sorted(EXTRA_SUFFIX_TO_FOLDER, key=len, reverse=True)) + r")$",
    re.IGNORECASE,
)
# The counter is only read after a "(Year)", so "Apollo 13-trailer" keeps its 13.
_NUMBERED_BASE_RE = re.compile(r"^(?P<base>.*\(\d{4}\)) (?P<number>\d{1,3})$")


def split_suffixed_stem(stem: str) -> Optional[Dict[str, Optional[str]]]:
    """``{base, number, suffix, category}`` of a "Title (Year) N-suffix" stem, else None.

    ``number`` is None for the first file of a type; ``category`` is None for
    a suffix without a category slug ("extra").
    """
    match = _SUFFIXED_STEM_RE.match(stem.strip())
    if not match or not match.group("base").strip():
        return None
    base, number = match.group("base").rstrip(), None
    numbered = _NUMBERED_BASE_RE.match(base)
    if numbered:
        base, number = numbered.group("base"), numbered.group("number")
    suffix = match.group("suffix").lower()
    return {
        "base": base,
        "number": number,
        "suffix": suffix,
        "category": FOLDER_TO_CATEGORY.get(EXTRA_SUFFIX_TO_FOLDER[suffix]),
    }


def suffixed_stem(base: str, category: str, number: Optional[int] = None) -> str:
    """The stem for the ``number``-th file of ``category`` (None or 1: the first, unnumbered)."""
    suffix = CATEGORY_TO_SUFFIX[category]
    if number is None or number <= 1:
        return f"{base}-{suffix}"
    return f"{base} {number}-{suffix}"


# ---------------------------------------------------------------------------
# Extras filed in type folders (how the library files them now)
# ---------------------------------------------------------------------------
# Jellyfin reads an extras folder ("deleted scenes", "featurettes", ...) inside
# a movie folder, a series folder or a season folder; the file name inside is
# free and is what Jellyfin shows as the extra's title:
#
#   Movies/<Title (Year) [imdbid-tt…]>/featurettes/Making Of.mkv
#   TV Shows/<Show (Year) [imdbid-tt…]>/Season 01/deleted scenes/Deleted Scene 2.mkv
#   TV Shows/<Show (Year) [imdbid-tt…]>/behind the scenes/Cast Interviews.mkv

MAX_EXTRA_NAME_LENGTH = 150


def clean_extra_name(name: Any, extension: Optional[str] = None) -> str:
    """``name`` made safe as a file name (no extension): invalid characters dropped,
    spaces collapsed, no leading or trailing dots / spaces. A trailing ``extension``
    typed with it is dropped. Raises ValueError when nothing is left or it is too long."""
    from services.path_builder import PathBuilder

    text = str(name or "").strip()
    if extension and text.lower().endswith(extension.lower()) and len(text) > len(extension):
        text = text[: -len(extension)]
    cleaned = PathBuilder.sanitize(text).strip(" .")
    if not cleaned:
        raise ValueError("The name is empty once characters a file name cannot hold are removed")
    if len(cleaned) > MAX_EXTRA_NAME_LENGTH:
        raise ValueError(f"The name is longer than {MAX_EXTRA_NAME_LENGTH} characters")
    return cleaned


def default_extra_name(category: Optional[str]) -> str:
    """The default name of an extra of ``category`` ("Deleted Scene"); "Extra" for no type."""
    return CATEGORY_LABELS.get(category or "", "Extra")


def numbered_name(base: str, taken: Iterable[str]) -> str:
    """``base``, else ``base 2``, ``base 3``...: the first whose lower-cased form is not in ``taken``."""
    used = {str(value).lower() for value in taken}
    number = 1
    while True:
        candidate = base if number == 1 else f"{base} {number}"
        if candidate.lower() not in used:
            return candidate
        number += 1


def extra_relative_dir(title_dir: str, category: str, season: Optional[int] = None) -> str:
    """The extras folder of ``category`` under ``title_dir`` (``<Category>/<title folder>``).

    ``season`` (shows only) puts it in that season's folder (``Season 01``, ``Specials``);
    None puts it at the title (movie or series) level. Raises ValueError for an unknown category.
    """
    from services.path_builder import ROLE_EPISODE, PathBuilder

    folder = CATEGORY_TO_FOLDER.get(category)
    if folder is None:
        raise ValueError(f"Unknown extras category: {category}")
    base = str(title_dir).replace("\\", "/").rstrip("/")
    if season is not None:
        base = f"{base}/{PathBuilder.season_folder(int(season), ROLE_EPISODE)}"
    return f"{base}/{folder}"
