"""
Global search (the search box in the web app's top bar).

  GET /api/search?q=&limit=   signed in; ``q`` needs at least 2 characters

One request looks through titles (movies and series), discs and tapes, library
files and storage locations (boxes and binders: their IDs and names) and
answers with the matches grouped, at most ``limit`` per group (default 5)::

    {
      "query": "ali",
      "groups": [
        {"kind": "titles",    "label": "Titles",        "items": [...], "more": false},
        {"kind": "discs",     "label": "Discs & Tapes", "items": [...], "more": true},
        {"kind": "files",     "label": "Library files", "items": [...], "more": false},
        {"kind": "locations", "label": "Shelves",       "items": [...], "more": false}
      ]
    }

Every group is always present, possibly empty. ``more`` says the group had
more matches than it shows. Matching is case-insensitive and a substring
match; ``%`` and ``_`` in the query are matched literally. Within a group an
exact match comes first, then matches that start with the query, then the
rest, each by name.

Item shapes (``kind`` tells them apart):

- title:    ``{kind, id, mediaType, title, year}`` (``mediaType`` is the route
  type the title page uses: movie / series / documentary / ...)
- disc:     ``{kind, id, title, format, storageType, storageId}``
- tape:     ``{kind, id, title, tapeLabel, tapeType, storageType, storageId}``
- file:     ``{kind, id, fileName, location, role, seasonNumber,
  episodeNumber, missing, discId, tapeId, title}`` where ``title`` is
  ``{id, mediaType, title}`` for the title the file belongs to, or null
- location: ``{kind, storageType, storageId, name}``
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from api import catalog as catalog_api
from api.media_files import derive_media_type
from api.mobile_auth import require_any_auth
from db.database import get_db
from db.models import Disc, GenericDataStore, MediaFile, Movie, Series, Tape

router = APIRouter(
    prefix="/api/search",
    tags=["Search"],
    dependencies=[Depends(require_any_auth)],
)

MIN_QUERY_LENGTH = 2
MAX_QUERY_LENGTH = 100
DEFAULT_LIMIT = 5
MAX_LIMIT = 10
# Rows read per table before ranking: enough that the best matches are among
# them, small enough to stay cheap on a big library.
CANDIDATES_PER_TABLE = 50
LOCATION_COLLECTION = "storage_locations"
LIKE_ESCAPE = "\\"


def like_pattern(query: str) -> str:
    """``%query%`` with the LIKE wildcards in ``query`` escaped (escape char ``\\``)."""
    escaped = (
        query.replace(LIKE_ESCAPE, LIKE_ESCAPE * 2)
        .replace("%", LIKE_ESCAPE + "%")
        .replace("_", LIKE_ESCAPE + "_")
    )
    return f"%{escaped}%"


def match_rank(text: Optional[str], query: str) -> int:
    """0 exact, 1 starts with the query, 2 contains it, 3 no match (case-insensitive)."""
    value = (text or "").casefold()
    wanted = query.casefold()
    if value == wanted:
        return 0
    if value.startswith(wanted):
        return 1
    if wanted in value:
        return 2
    return 3


def rank_items(
    items: Iterable[Dict[str, Any]],
    query: str,
    texts: Any,
    name: Any,
) -> List[Dict[str, Any]]:
    """Best match first: the lowest rank over ``texts(item)``, then ``name(item)``."""
    def key(item: Dict[str, Any]) -> Tuple[int, str]:
        rank = min((match_rank(text, query) for text in texts(item)), default=3)
        return rank, (name(item) or "").casefold()
    return sorted(items, key=key)


def _year(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    return text[:4] if len(text) >= 4 and text[:4].isdigit() else None


def _series_years(row: Series) -> Optional[str]:
    years = [str(y) for y in (row.running_years or []) if y]
    if years:
        return years[0] if len(years) == 1 else f"{years[0]}–{years[-1]}"
    raw = row.raw_data or {}
    running = raw.get("runningDates") if isinstance(raw, dict) else None
    return str(running) if running else None


def _title_item(kind: str, row: Any) -> Dict[str, Any]:
    record = catalog_api._row_to_dict(row)
    return {
        "kind": "title",
        "id": row.id,
        "mediaType": derive_media_type(record) if kind == "movie" else "series",
        "title": row.title,
        "year": _year(row.release_date) if kind == "movie" else _series_years(row),
    }


async def _search_titles(db: AsyncSession, query: str, pattern: str) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for kind, model in (("movie", Movie), ("series", Series)):
        result = await db.execute(
            select(model)
            .where(or_(model.title.ilike(pattern, escape=LIKE_ESCAPE), model.imdb_id == query))
            .order_by(model.title)
            .limit(CANDIDATES_PER_TABLE)
        )
        items.extend(_title_item(kind, row) for row in result.scalars().all())
    return rank_items(items, query, lambda i: (i["title"],), lambda i: i["title"])


async def _search_discs(db: AsyncSession, query: str, pattern: str) -> List[Dict[str, Any]]:
    discs = await db.execute(
        select(Disc)
        .where(or_(
            Disc.title.ilike(pattern, escape=LIKE_ESCAPE),
            Disc.barcode == query,
        ))
        .order_by(Disc.title)
        .limit(CANDIDATES_PER_TABLE)
    )
    tapes = await db.execute(
        select(Tape)
        .where(or_(
            Tape.title.ilike(pattern, escape=LIKE_ESCAPE),
            Tape.tape_label.ilike(pattern, escape=LIKE_ESCAPE),
            Tape.barcode == query,
        ))
        .order_by(Tape.title)
        .limit(CANDIDATES_PER_TABLE)
    )
    items: List[Dict[str, Any]] = [
        {
            "kind": "disc",
            "id": row.id,
            "title": row.title,
            "format": row.format,
            "storageType": row.storage_type,
            "storageId": row.storage_id,
        }
        for row in discs.scalars().all()
    ]
    items.extend(
        {
            "kind": "tape",
            "id": row.id,
            "title": row.title,
            "tapeLabel": row.tape_label,
            "tapeType": row.tape_type,
            "storageType": row.storage_type,
            "storageId": row.storage_id,
        }
        for row in tapes.scalars().all()
    )
    return rank_items(
        items, query,
        lambda i: (i["title"], i.get("tapeLabel")),
        lambda i: i["title"],
    )


async def _search_files(db: AsyncSession, query: str, pattern: str) -> List[Dict[str, Any]]:
    result = await db.execute(
        select(MediaFile)
        .where(MediaFile.file_name.ilike(pattern, escape=LIKE_ESCAPE))
        .order_by(MediaFile.file_name)
        .limit(CANDIDATES_PER_TABLE)
    )
    rows = list(result.scalars().all())

    # The title each file belongs to, so the result can name it and link to it.
    titles: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for kind, model, ids in (
        ("movie", Movie, sorted({r.movie_id for r in rows if r.movie_id})),
        ("series", Series, sorted({r.series_id for r in rows if r.series_id})),
    ):
        if not ids:
            continue
        found = await db.execute(select(model).where(model.id.in_(ids)))
        for row in found.scalars().all():
            item = _title_item(kind, row)
            titles[(kind, row.id)] = {"id": item["id"], "mediaType": item["mediaType"], "title": item["title"]}

    items = []
    for row in rows:
        title = None
        if row.movie_id:
            title = titles.get(("movie", row.movie_id))
        elif row.series_id:
            title = titles.get(("series", row.series_id))
        items.append({
            "kind": "file",
            "id": row.id,
            "fileName": row.file_name,
            "location": row.location,
            "role": row.role,
            "seasonNumber": row.season_number,
            "episodeNumber": row.episode_number,
            "missing": bool(row.missing_since) or row.is_available is False,
            "discId": row.disc_id,
            "tapeId": row.tape_id,
            "title": title,
        })
    return rank_items(items, query, lambda i: (i["fileName"],), lambda i: i["fileName"])


async def _search_locations(db: AsyncSession, query: str, pattern: str) -> List[Dict[str, Any]]:
    found: Dict[Tuple[str, str], Dict[str, Any]] = {}

    # Named (or described) locations: a small collection, matched here on ID and name.
    meta_rows = await db.execute(
        select(GenericDataStore).where(GenericDataStore.collection == LOCATION_COLLECTION)
    )
    names: Dict[Tuple[str, str], Optional[str]] = {}
    for row in meta_rows.scalars().all():
        if ":" not in (row.id or ""):
            continue
        storage_type, storage_id = row.id.split(":", 1)
        data = row.data if isinstance(row.data, dict) else {}
        name = data.get("name") if isinstance(data.get("name"), str) else None
        names[(storage_type, storage_id)] = name
        if match_rank(storage_id, query) < 3 or match_rank(name, query) < 3:
            found[(storage_type, storage_id)] = {
                "kind": "location", "storageType": storage_type, "storageId": storage_id, "name": name,
            }

    # A location exists as soon as a disc or tape names it, with or without a name.
    for model in (Disc, Tape):
        result = await db.execute(
            select(model.storage_type, model.storage_id)
            .where(
                model.storage_type.isnot(None),
                model.storage_id.ilike(pattern, escape=LIKE_ESCAPE),
            )
            .limit(CANDIDATES_PER_TABLE * 4)
        )
        for storage_type, storage_id in result.all():
            key = (storage_type, storage_id)
            if key not in found:
                found[key] = {
                    "kind": "location", "storageType": storage_type, "storageId": storage_id,
                    "name": names.get(key),
                }

    return rank_items(
        found.values(), query,
        lambda i: (i["storageId"], i.get("name")),
        lambda i: f"{i['storageType']} {i['storageId']}",
    )


def _group(kind: str, label: str, items: List[Dict[str, Any]], limit: int) -> Dict[str, Any]:
    return {"kind": kind, "label": label, "items": items[:limit], "more": len(items) > limit}


@router.get("")
async def search(
    q: str = Query(..., max_length=MAX_QUERY_LENGTH),
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    query = " ".join(q.split())
    if len(query) < MIN_QUERY_LENGTH:
        raise HTTPException(status_code=422, detail={
            "type": "ValidationError",
            "code": "QUERY_TOO_SHORT",
            "message": f"Type at least {MIN_QUERY_LENGTH} characters to search.",
        })
    pattern = like_pattern(query)
    return {
        "query": query,
        "groups": [
            _group("titles", "Titles", await _search_titles(db, query, pattern), limit),
            _group("discs", "Discs & Tapes", await _search_discs(db, query, pattern), limit),
            _group("files", "Library files", await _search_files(db, query, pattern), limit),
            _group("locations", "Shelves", await _search_locations(db, query, pattern), limit),
        ],
    }
