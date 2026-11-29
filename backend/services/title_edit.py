"""Editing a catalog title (a ``movies`` / ``series`` row) from its page.

Pure rules, no database: ``validate`` turns a request body into a ``TitleEdit``
(or raises ``EditError`` with the sentence the form shows), ``apply`` returns
the edited copy of the record document, and ``merge_provider_data`` folds a
fresh OMDb / TMDB answer into it. The route (api/title_edit.py) loads the row,
calls these, and mirrors the document onto the columns the same way a full
save does.

What an edit touches:

- **title**: the document's ``title``.
- **year**: a movie's ``releaseDate`` / a show's ``runningYears`` and
  ``runningDates``, plus ``year``. A date that already falls in that year is
  kept as it is.
- **type** (movies table only): ``mediaSubType``. It wins over the type read
  from the title's folder, so a documentary filed under Movies can be marked as
  one without moving it.
- **imdbId / tmdbId**: every field the app reads them from. The stored OMDb /
  TMDB answer belongs to the old id, so it is dropped with it.

Files are never renamed here. A title whose folder or file names no longer
match shows up on the To-Do list under "Needs renaming".
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

MOVIE_TYPES = ("movie", "documentary", "live_performance", "home_video")
FIELDS = ("title", "year", "type", "imdbId", "tmdbId")
YEAR_MIN, YEAR_MAX = 1870, 2100

_IMDB_RE = re.compile(r"tt\d{7,9}")
_IMDB_IN_TEXT_RE = re.compile(r"tt\d{7,9}")
_TMDB_RE = re.compile(r"\d{1,9}")
_LEADING_YEAR_RE = re.compile(r"^\s*(?:19|20)\d{2}")
_UNSET = object()


class EditError(ValueError):
    """A value the form sent is not usable; ``field`` names the input."""

    def __init__(self, field_name: str, message: str):
        super().__init__(message)
        self.field = field_name
        self.message = message


@dataclass
class TitleEdit:
    """Only the fields the request named are set; the rest stay ``_UNSET``."""

    title: Any = _UNSET
    year: Any = _UNSET  # int or None (clear)
    type: Any = _UNSET
    imdb_id: Any = _UNSET  # str or None (clear)
    tmdb_id: Any = _UNSET  # str of digits or None (clear)
    named: List[str] = field(default_factory=list)

    def has(self, name: str) -> bool:
        return name in self.named


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def validate(kind: str, body: Dict[str, Any]) -> TitleEdit:
    """``body`` holds any of title, year, type, imdbId, tmdbId."""
    edit = TitleEdit()
    if "title" in body:
        title = body["title"]
        if not isinstance(title, str) or not title.strip():
            raise EditError("title", "A title needs a name.")
        if len(title.strip()) > 300:
            raise EditError("title", "The title is too long (300 characters at most).")
        edit.title = title.strip()
        edit.named.append("title")
    if "year" in body:
        year = body["year"]
        if _blank(year):
            edit.year = None
        else:
            if isinstance(year, bool) or not re.fullmatch(r"\d{4}", str(year).strip()):
                raise EditError("year", "The year is four digits, for example 1994.")
            edit.year = int(str(year).strip())
            if not YEAR_MIN <= edit.year <= YEAR_MAX:
                raise EditError("year", f"The year must be between {YEAR_MIN} and {YEAR_MAX}.")
        edit.named.append("year")
    if "type" in body and not _blank(body["type"]):
        value = body["type"]
        if kind == "series":
            if value != "series":
                raise EditError("type", "A show cannot be changed into another type.")
        elif value not in MOVIE_TYPES:
            raise EditError("type", "The type must be Movie, Documentary, Live performance or Home video.")
        else:
            edit.type = value
            edit.named.append("type")
    if "imdbId" in body:
        value = body["imdbId"]
        if _blank(value):
            edit.imdb_id = None
        else:
            found = _IMDB_IN_TEXT_RE.search(str(value))
            # A pasted imdb.com address is fine; anything else has to be the id itself.
            if not found or not (_IMDB_RE.fullmatch(str(value).strip()) or "imdb.com" in str(value)):
                raise EditError("imdbId", "An IMDb ID looks like tt0111161.")
            edit.imdb_id = found.group(0)
        edit.named.append("imdbId")
    if "tmdbId" in body:
        value = body["tmdbId"]
        if _blank(value):
            edit.tmdb_id = None
        else:
            text = str(value).strip()
            if isinstance(value, bool) or not _TMDB_RE.fullmatch(text):
                raise EditError("tmdbId", "A TMDB ID is a number, for example 278.")
            edit.tmdb_id = str(int(text))
        edit.named.append("tmdbId")
    return edit


# ---------------------------------------------------------------------------
# Reading the record
# ---------------------------------------------------------------------------

def _external(record: Dict[str, Any]) -> Dict[str, Any]:
    value = record.get("externalIds")
    return dict(value) if isinstance(value, dict) else {}


def imdb_of(record: Dict[str, Any]) -> Optional[str]:
    for value in (_external(record).get("imdbId"), record.get("imdbId"), record.get("imdbID")):
        if isinstance(value, str) and _IMDB_RE.fullmatch(value.strip()):
            return value.strip()
    return None


def tmdb_of(record: Dict[str, Any]) -> Optional[str]:
    tmdb_data = record.get("tmdbData") if isinstance(record.get("tmdbData"), dict) else {}
    for value in (_external(record).get("tmdbId"), record.get("tmdbId"), tmdb_data.get("id")):
        if value is None or isinstance(value, bool):
            continue
        text = str(value).strip()
        if _TMDB_RE.fullmatch(text):
            return str(int(text))
    return None


def current_values(kind: str, record: Dict[str, Any], *, year: Optional[int], media_type: str) -> Dict[str, Any]:
    """What the edit form starts from."""
    return {
        "title": record.get("title") or "",
        "year": year,
        "type": "series" if kind == "series" else (media_type if media_type in MOVIE_TYPES else "movie"),
        "imdbId": imdb_of(record),
        "tmdbId": tmdb_of(record),
    }


# ---------------------------------------------------------------------------
# Applying
# ---------------------------------------------------------------------------

def _set_imdb(record: Dict[str, Any], imdb_id: Optional[str]) -> None:
    external = _external(record)
    if imdb_id:
        external["imdbId"] = imdb_id
        record["imdbId"] = imdb_id
        if "imdbID" in record:
            record["imdbID"] = imdb_id
    else:
        external.pop("imdbId", None)
        record.pop("imdbId", None)
        record.pop("imdbID", None)
    record["externalIds"] = external


def _set_tmdb(record: Dict[str, Any], tmdb_id: Optional[str]) -> None:
    external = _external(record)
    if tmdb_id:
        # The web reads externalIds.tmdbId as a number.
        external["tmdbId"] = int(tmdb_id)
        record["tmdbId"] = tmdb_id
    else:
        external.pop("tmdbId", None)
        record.pop("tmdbId", None)
    record["externalIds"] = external


def _set_year(kind: str, record: Dict[str, Any], year: Optional[int]) -> None:
    if year is None:
        for key in ("year", "releaseDate", "release_date", "runningYears", "running_years", "runningDates"):
            record.pop(key, None)
        return
    record["year"] = year
    if kind == "series":
        record["runningYears"] = [str(year)]
        dates = record.get("runningDates")
        if isinstance(dates, str) and _LEADING_YEAR_RE.match(dates):
            record["runningDates"] = _LEADING_YEAR_RE.sub(str(year), dates, count=1)
        else:
            record["runningDates"] = str(year)
        record.pop("running_years", None)
    else:
        record["releaseDate"] = str(year)
        record.pop("release_date", None)


def apply(kind: str, record: Dict[str, Any], edit: TitleEdit, *, year: Optional[int], media_type: str) -> tuple[Dict[str, Any], List[str]]:
    """``(edited copy of record, names of the fields that changed)``.

    ``year`` and ``media_type`` are what the record reads as now (the year
    rules and the type rules live with their readers, so the caller passes
    them in).
    """
    before = current_values(kind, record, year=year, media_type=media_type)
    after = dict(record)
    changed: List[str] = []

    if edit.has("title") and edit.title != before["title"]:
        after["title"] = edit.title
        changed.append("title")
    if edit.has("year") and edit.year != before["year"]:
        _set_year(kind, after, edit.year)
        changed.append("year")
    if edit.has("type") and edit.type != before["type"]:
        after["mediaSubType"] = edit.type
        after.pop("subType", None)
        changed.append("type")
    if edit.has("imdbId") and edit.imdb_id != before["imdbId"]:
        _set_imdb(after, edit.imdb_id)
        after.pop("omdbData", None)
        changed.append("imdbId")
    if edit.has("tmdbId") and edit.tmdb_id != before["tmdbId"]:
        _set_tmdb(after, edit.tmdb_id)
        after.pop("tmdbData", None)
        changed.append("tmdbId")
    return after, changed


# ---------------------------------------------------------------------------
# Details from OMDb / TMDB
# ---------------------------------------------------------------------------

def _omdb_list(omdb: Dict[str, Any], key: str) -> List[str]:
    value = omdb.get(key)
    if not isinstance(value, str) or value in ("", "N/A"):
        return []
    return [part.strip() for part in value.split(",") if part.strip()]


def _omdb_text(omdb: Dict[str, Any], key: str) -> Optional[str]:
    value = omdb.get(key)
    return value if isinstance(value, str) and value not in ("", "N/A") else None


def provider_summary(kind: str, omdb: Optional[Dict[str, Any]], tmdb: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Title, year and ids as the providers give them (OMDb first, like the rest of the app)."""
    omdb = omdb or {}
    tmdb = tmdb or {}
    year_text = _omdb_text(omdb, "Year") or tmdb.get("release_date") or tmdb.get("first_air_date") or ""
    year_match = re.search(r"(?:19|20)\d{2}", str(year_text))
    tmdb_external = tmdb.get("external_ids") if isinstance(tmdb.get("external_ids"), dict) else {}
    imdb_id = _omdb_text(omdb, "imdbID") or tmdb.get("imdb_id") or tmdb_external.get("imdb_id")
    return {
        "found": bool(omdb or tmdb),
        "title": _omdb_text(omdb, "Title") or tmdb.get("title") or tmdb.get("name"),
        "year": int(year_match.group(0)) if year_match else None,
        "imdbId": imdb_id if isinstance(imdb_id, str) and _IMDB_RE.fullmatch(imdb_id) else None,
        "tmdbId": str(tmdb["id"]) if tmdb.get("id") else None,
        "overview": _omdb_text(omdb, "Plot") or tmdb.get("overview") or None,
        "sources": [name for name, data in (("IMDb", omdb), ("TMDB", tmdb)) if data],
    }


def merge_provider_data(
    kind: str,
    record: Dict[str, Any],
    omdb: Optional[Dict[str, Any]],
    tmdb: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """The record with fresh OMDb / TMDB answers and the fields the app derives from them.

    Title and year are left alone: they are what the person typed (or looked
    up) in the form. A provider that did not answer leaves its stored copy as
    it was.
    """
    after = dict(record)
    if omdb:
        after["omdbData"] = omdb
        if _omdb_text(omdb, "Runtime"):
            after["runtime"] = omdb["Runtime"]
        for key, source in (("genres", "Genre"), ("languages", "Language"), ("countryOfOrigin", "Country")):
            values = _omdb_list(omdb, source)
            if values:
                after[key] = values
        if _omdb_text(omdb, "Plot"):
            after["plot"] = omdb["Plot"]
        if not imdb_of(after) and _omdb_text(omdb, "imdbID"):
            _set_imdb(after, omdb["imdbID"])
    if tmdb:
        after["tmdbData"] = tmdb
        if tmdb.get("id"):
            _set_tmdb(after, str(tmdb["id"]))
        if not after.get("plot") and tmdb.get("overview"):
            after["plot"] = tmdb["overview"]
        if not after.get("genres"):
            names = [g.get("name") for g in tmdb.get("genres") or [] if isinstance(g, dict) and g.get("name")]
            if names:
                after["genres"] = names
        external = tmdb.get("external_ids") if isinstance(tmdb.get("external_ids"), dict) else {}
        imdb_id = tmdb.get("imdb_id") or external.get("imdb_id")
        if not imdb_of(after) and isinstance(imdb_id, str) and _IMDB_RE.fullmatch(imdb_id):
            _set_imdb(after, imdb_id)
    return after
