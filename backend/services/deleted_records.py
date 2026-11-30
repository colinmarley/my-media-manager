"""A record of what was deleted from the catalog, and putting it back.

Every catalog delete (a title, disc, tape, release, wishlist entry or a
location's name and notes) calls one of the ``record_*`` functions first, with
the session of the delete: the snapshot is added to that session, so it is
committed with the delete or rolled back with it. A snapshot holds:

* ``data``: every column of the row as stored (``raw_data`` included), in a
  JSON-safe form (dates as ISO text);
* ``links``: what pointed at the row and is lost or loosened by the delete:
  the files linked to it (``media_files`` keeps them, with the link set to
  null), its title links, loans, release contents and rips, and a disc's
  automatic one-disc release.

:func:`restore` recreates the row with its original id and data when nothing
has that id now, then puts back what it can: files whose link is still empty
are linked again, title links, loans and contents are added back. What it
cannot bring back (a file linked to something else since, a file gone from
the index, a series' seasons and episodes) is returned as ``problems``, one
plain sentence each, for the Activity page to show.

The Activity page reads :func:`list_entries`; the retention job purges rows
older than ``retention_deleted_records_days``.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional

import sqlalchemy as sa
from sqlalchemy import select

from db.models import (
    DeletedRecord,
    Disc,
    DiscMediaLink,
    DiscRip,
    DiscSet,
    Episode,
    GenericDataStore,
    Loan,
    MediaFile,
    Movie,
    ReleaseContent,
    Season,
    Series,
    Tape,
    TapeMediaLink,
)

KIND_MOVIE = "movie"
KIND_SERIES = "series"
KIND_DISC = "disc"
KIND_TAPE = "tape"
KIND_RELEASE = "release"
KIND_WISHLIST = "wishlist"
KIND_LOCATION = "location"

MODELS = {
    KIND_MOVIE: Movie,
    KIND_SERIES: Series,
    KIND_DISC: Disc,
    KIND_TAPE: Tape,
    KIND_RELEASE: DiscSet,
}
COLLECTIONS = {KIND_WISHLIST: "wishlist", KIND_LOCATION: "storage_locations"}
KINDS = tuple(MODELS) + tuple(COLLECTIONS)

LABELS = {
    KIND_MOVIE: "Title",
    KIND_SERIES: "Title",
    KIND_DISC: "Disc",
    KIND_TAPE: "Tape",
    KIND_RELEASE: "Release",
    KIND_WISHLIST: "Wishlist entry",
    KIND_LOCATION: "Location",
}

PACKAGING_LOOSE = "loose"  # same value as api.catalog.PACKAGING_LOOSE


class RestoreError(Exception):
    """A snapshot that cannot be restored; ``code`` picks the HTTP status."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------------------
# Rows <-> JSON
# ---------------------------------------------------------------------------

def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    return str(value)


def column_values(row: Any) -> Dict[str, Any]:
    """Every column of an ORM row, JSON-safe, keyed by column name ({} for anything else)."""
    table = getattr(type(row), "__table__", None)
    if table is None:
        return {}
    return {column.name: _jsonable(getattr(row, column.key, None)) for column in table.columns}


def _from_json(column: sa.Column, value: Any) -> Any:
    if value is None:
        return None
    if isinstance(column.type, sa.DateTime) and isinstance(value, str):
        return datetime.fromisoformat(value)
    if isinstance(column.type, sa.Date) and isinstance(value, str):
        return date.fromisoformat(value[:10])
    return value


def row_from_values(model: Any, values: Dict[str, Any]) -> Any:
    """A new ORM row of ``model`` from :func:`column_values` output. ``updated_at`` is left to its default."""
    row = model()
    for column in model.__table__.columns:
        if column.name in values and column.name != "updated_at":
            setattr(row, column.key, _from_json(column, values[column.name]))
    return row


# ---------------------------------------------------------------------------
# Snapshots
# ---------------------------------------------------------------------------

async def _ids(db: Any, statement: Any) -> List[str]:
    return [row[0] for row in (await db.execute(statement)).all() if row and row[0] is not None]


async def _rows(db: Any, statement: Any) -> List[Any]:
    return list((await db.execute(statement)).scalars().all())


def _add(db: Any, kind: str, record_id: str, name: Any, data: Dict[str, Any],
         links: Dict[str, Any], note: Optional[str] = None) -> DeletedRecord:
    entry = DeletedRecord(
        id=str(uuid.uuid4()),
        kind=kind,
        record_id=str(record_id),
        name=str(name) if name not in (None, "") else None,
        data=data,
        links=links,
        note=note,
        deleted_at=datetime.now(timezone.utc),
    )
    db.add(entry)
    return entry


async def record_title(db: Any, kind: str, row: Any, note: Optional[str] = None) -> DeletedRecord:
    """A movie or series, with the files linked to it (and a series' season and episode counts)."""
    model = MODELS[kind]
    column = MediaFile.movie_id if model is Movie else MediaFile.series_id
    links: Dict[str, Any] = {"files": await _ids(db, select(MediaFile.id).where(column == row.id))}
    if model is Series:
        links["seasons"] = len(await _ids(db, select(Season.id).where(Season.series_id == row.id)))
        links["episodes"] = len(await _ids(db, select(Episode.id).where(Episode.series_id == row.id)))
    return _add(db, kind, row.id, row.title, column_values(row), links, note)


async def record_disc(db: Any, row: Disc, note: Optional[str] = None) -> DeletedRecord:
    links: Dict[str, Any] = {
        "files": await _ids(db, select(MediaFile.id).where(MediaFile.disc_id == row.id)),
        "titles": [column_values(link) for link in await _rows(
            db, select(DiscMediaLink).where(DiscMediaLink.disc_id == row.id))],
        "loans": [column_values(loan) for loan in await _rows(
            db, select(Loan).where(Loan.item_type == "disc", Loan.item_id == row.id))],
        "rips": await _ids(db, select(DiscRip.id).where(DiscRip.disc_id == row.id)),
        "release": None,
    }
    if row.set_id:
        release = (await db.execute(select(DiscSet).where(DiscSet.id == row.set_id))).scalar_one_or_none()
        if release is not None:
            links["release"] = column_values(release)
    return _add(db, KIND_DISC, row.id, row.title, column_values(row), links, note)


async def record_tape(db: Any, row: Tape, note: Optional[str] = None) -> DeletedRecord:
    links = {
        "files": await _ids(db, select(MediaFile.id).where(MediaFile.tape_id == row.id)),
        "titles": [column_values(link) for link in await _rows(
            db, select(TapeMediaLink).where(TapeMediaLink.tape_id == row.id))],
        "loans": [column_values(loan) for loan in await _rows(
            db, select(Loan).where(Loan.item_type == "tape", Loan.item_id == row.id))],
    }
    return _add(db, KIND_TAPE, row.id, row.title, column_values(row), links, note)


async def record_release(db: Any, row: DiscSet, note: Optional[str] = None) -> DeletedRecord:
    links = {
        "contents": [column_values(c) for c in await _rows(
            db, select(ReleaseContent).where(ReleaseContent.release_id == row.id))],
        "files": await _ids(db, select(MediaFile.id).where(MediaFile.release_id == row.id)),
        "rips": await _ids(db, select(DiscRip.id).where(DiscRip.release_id == row.id)),
    }
    return _add(db, KIND_RELEASE, row.id, row.title, column_values(row), links, note)


def record_document(db: Any, kind: str, row: GenericDataStore, name: Any = None) -> DeletedRecord:
    """A wishlist entry or a location's name/capacity/notes (``generic_data`` rows)."""
    data = dict(row.data or {}) if isinstance(row.data, dict) else {}
    if name is None:
        name = data.get("title") if kind == KIND_WISHLIST else location_name(row.id, data)
    return _add(db, kind, row.id, name, {"collection": row.collection, "data": _jsonable(data)}, {})


def location_name(doc_id: str, data: Dict[str, Any]) -> str:
    where = str(doc_id).replace(":", " ", 1)
    label = data.get("name")
    return f"{where} ({label})" if label else where


# ---------------------------------------------------------------------------
# Listing
# ---------------------------------------------------------------------------

def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def links_summary(kind: str, links: Dict[str, Any]) -> Optional[str]:
    """ "3 files, 1 title link, 1 loan" — what was linked to the record."""
    links = links if isinstance(links, dict) else {}
    parts = []
    counts = (
        ("files", "file"), ("titles", "title link"), ("contents", "title"),
        ("loans", "loan"), ("rips", "rip record"),
    )
    for key, word in counts:
        value = links.get(key)
        if isinstance(value, list) and value:
            parts.append(_plural(len(value), word))
    if kind == KIND_SERIES and links.get("episodes"):
        parts.append(_plural(int(links["episodes"]), "episode"))
    return ", ".join(parts) or None


def _iso(value: Any) -> Optional[str]:
    if not isinstance(value, datetime):
        return None
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).isoformat()


def entry_dict(row: DeletedRecord) -> Dict[str, Any]:
    restored = row.restored_at is not None
    return {
        "id": row.id,
        "kind": row.kind,
        "kindLabel": LABELS.get(row.kind, row.kind),
        "recordId": row.record_id,
        "name": row.name or "(no name)",
        "deletedAt": _iso(row.deleted_at),
        "restoredAt": _iso(row.restored_at),
        "note": row.note,
        "linked": links_summary(row.kind, row.links or {}),
        "state": "restored" if restored else "deleted",
        "canRestore": not restored and row.kind in KINDS,
    }


async def list_entries(db: Any, limit: int = 50, offset: int = 0) -> Dict[str, Any]:
    """``{items, total}``: deleted records, newest first."""
    rows = await _rows(db, select(DeletedRecord).order_by(DeletedRecord.deleted_at.desc()))
    start = max(0, offset)
    return {"items": [entry_dict(r) for r in rows[start:start + max(0, limit)]], "total": len(rows)}


# ---------------------------------------------------------------------------
# Restore
# ---------------------------------------------------------------------------

def _files_problem(missing: int, elsewhere: int, what: str) -> List[str]:
    problems = []
    if elsewhere:
        problems.append(
            f"{_plural(elsewhere, 'file')} linked to this {what} {'is' if elsewhere == 1 else 'are'} "
            f"linked to something else now, so {'it was' if elsewhere == 1 else 'they were'} left there."
        )
    if missing:
        problems.append(
            f"{_plural(missing, 'file')} linked to this {what} {'is' if missing == 1 else 'are'} "
            "no longer in the library index."
        )
    return problems


async def _relink_files(db: Any, file_ids: List[str], attr: str, value: str, what: str,
                        extra: Optional[Dict[str, Any]] = None) -> tuple[int, List[str]]:
    relinked = missing = elsewhere = 0
    for file_id in file_ids or []:
        media_file = (await db.execute(select(MediaFile).where(MediaFile.id == file_id))).scalar_one_or_none()
        if media_file is None:
            missing += 1
            continue
        current = getattr(media_file, attr)
        if current is None:
            setattr(media_file, attr, value)
            for key, extra_value in (extra or {}).items():
                if key == "source_kind":
                    if not media_file.source_kind:
                        media_file.source_kind = extra_value
                elif getattr(media_file, key) is None:
                    setattr(media_file, key, extra_value)
            relinked += 1
        elif current != value:
            elsewhere += 1
        else:
            relinked += 1
    return relinked, _files_problem(missing, elsewhere, what)


async def _exists(db: Any, model: Any, key: Any) -> bool:
    return (await db.execute(select(model.id).where(model.id == key))).scalar_one_or_none() is not None


async def _restore_title(db: Any, entry: DeletedRecord) -> List[str]:
    model = MODELS[entry.kind]
    data = dict(entry.data or {})
    imdb_id = data.get("imdb_id")
    if imdb_id:
        clash = (await db.execute(
            select(model).where(model.imdb_id == imdb_id).limit(1)
        )).scalar_one_or_none()
        if clash is not None:
            raise RestoreError(
                "DUPLICATE",
                f"{clash.title} has the same IMDb ID now, so restoring would make a second copy. Nothing was changed.",
            )
    row = row_from_values(model, data)
    problems: List[str] = []
    if model is Series:
        row.episodes_synced_at = None
        if (entry.links or {}).get("episodes") or (entry.links or {}).get("seasons"):
            problems.append("Its seasons and episodes were not kept. Fetch them again from the title's Episodes tab.")
    db.add(row)
    await db.flush()
    attr = "movie_id" if model is Movie else "series_id"
    _count, file_problems = await _relink_files(db, (entry.links or {}).get("files") or [], attr, row.id, "title")
    return problems + file_problems


async def _restore_loans(db: Any, item_type: str, item_id: str, loans: List[Dict[str, Any]]) -> List[str]:
    problems = []
    for values in loans or []:
        if await _exists(db, Loan, values.get("id")):
            continue
        if values.get("returned_on") is None:
            open_now = (await db.execute(select(Loan.id).where(
                Loan.item_type == item_type, Loan.item_id == item_id, Loan.returned_on.is_(None),
            ).limit(1))).scalar_one_or_none()
            if open_now is not None:
                problems.append("Its loan was not put back: it is lent out again already.")
                continue
        db.add(row_from_values(Loan, values))
    return problems


def _new_loose_release(disc: Disc, release_id: Optional[str] = None) -> DiscSet:
    return DiscSet(
        id=release_id or str(uuid.uuid4()), packaging=PACKAGING_LOOSE, raw_data={},
        title=disc.title or "Untitled", barcode=disc.barcode, edition=disc.edition,
    )


async def _restore_disc(db: Any, entry: DeletedRecord) -> List[str]:
    data = dict(entry.data or {})
    links = entry.links or {}
    problems: List[str] = []
    disc = row_from_values(Disc, data)
    raw = dict(disc.raw_data or {})

    set_id = disc.set_id
    if not set_id or not await _exists(db, DiscSet, set_id):
        snapshot = links.get("release") or {}
        if set_id and snapshot.get("packaging") == PACKAGING_LOOSE:
            # Its automatic one-disc release went with it: bring that back under its old id.
            release = row_from_values(DiscSet, snapshot)
        else:
            if set_id:
                problems.append("The box it was in has been deleted, so it is back as a loose disc.")
                if raw.get("setId"):
                    raw.pop("setId", None)
                    disc.raw_data = raw
            release = _new_loose_release(disc)
        db.add(release)
        await db.flush()
        disc.set_id = release.id

    db.add(disc)
    await db.flush()

    for values in links.get("titles") or []:
        found = (await db.execute(select(DiscMediaLink).where(
            DiscMediaLink.disc_id == disc.id,
            DiscMediaLink.media_type == values.get("media_type"),
            DiscMediaLink.media_id == values.get("media_id"),
        ))).scalar_one_or_none()
        if found is None:
            db.add(row_from_values(DiscMediaLink, values))

    _count, file_problems = await _relink_files(
        db, links.get("files") or [], "disc_id", disc.id, "disc",
        extra={"release_id": disc.set_id, "source_kind": "disc"},
    )
    problems += file_problems
    problems += await _restore_loans(db, "disc", disc.id, links.get("loans") or [])
    for rip_id in links.get("rips") or []:
        rip = (await db.execute(select(DiscRip).where(DiscRip.id == rip_id))).scalar_one_or_none()
        if rip is not None and rip.disc_id is None:
            rip.disc_id = disc.id
    return problems


async def _restore_tape(db: Any, entry: DeletedRecord) -> List[str]:
    data = dict(entry.data or {})
    links = entry.links or {}
    problems: List[str] = []
    tape = row_from_values(Tape, data)
    if tape.set_id and not await _exists(db, DiscSet, tape.set_id):
        problems.append("The box it was in has been deleted, so it is back without a box.")
        tape.set_id = None
        raw = dict(tape.raw_data or {})
        raw.pop("setId", None)
        tape.raw_data = raw
    db.add(tape)
    await db.flush()
    for values in links.get("titles") or []:
        found = (await db.execute(select(TapeMediaLink).where(
            TapeMediaLink.tape_id == tape.id,
            TapeMediaLink.media_type == values.get("media_type"),
            TapeMediaLink.media_id == values.get("media_id"),
        ))).scalar_one_or_none()
        if found is None:
            db.add(row_from_values(TapeMediaLink, values))
    _count, file_problems = await _relink_files(
        db, links.get("files") or [], "tape_id", tape.id, "tape", extra={"source_kind": "tape"},
    )
    problems += file_problems
    problems += await _restore_loans(db, "tape", tape.id, links.get("loans") or [])
    return problems


async def _restore_release(db: Any, entry: DeletedRecord) -> List[str]:
    links = entry.links or {}
    release = row_from_values(DiscSet, dict(entry.data or {}))
    db.add(release)
    await db.flush()
    for values in links.get("contents") or []:
        if not await _exists(db, ReleaseContent, values.get("id")):
            db.add(row_from_values(ReleaseContent, values))
    _count, problems = await _relink_files(db, links.get("files") or [], "release_id", release.id, "release")
    for rip_id in links.get("rips") or []:
        rip = (await db.execute(select(DiscRip).where(DiscRip.id == rip_id))).scalar_one_or_none()
        if rip is not None and rip.release_id is None:
            rip.release_id = release.id
    return problems


async def _restore_document(db: Any, entry: DeletedRecord) -> List[str]:
    data = dict(entry.data or {})
    db.add(GenericDataStore(
        id=entry.record_id,
        collection=data.get("collection") or COLLECTIONS[entry.kind],
        data=dict(data.get("data") or {}),
    ))
    return []


async def _id_taken(db: Any, entry: DeletedRecord) -> bool:
    if entry.kind in MODELS:
        return await _exists(db, MODELS[entry.kind], entry.record_id)
    collection = (entry.data or {}).get("collection") or COLLECTIONS[entry.kind]
    found = (await db.execute(select(GenericDataStore.id).where(
        GenericDataStore.collection == collection, GenericDataStore.id == entry.record_id,
    ))).scalar_one_or_none()
    return found is not None


_RESTORERS = {
    KIND_MOVIE: _restore_title,
    KIND_SERIES: _restore_title,
    KIND_DISC: _restore_disc,
    KIND_TAPE: _restore_tape,
    KIND_RELEASE: _restore_release,
    KIND_WISHLIST: _restore_document,
    KIND_LOCATION: _restore_document,
}


async def restore(db: Any, entry_id: str) -> Dict[str, Any]:
    """Recreate the record of one snapshot. Flushes; the caller commits.

    Returns ``{entry, problems}``; raises :class:`RestoreError` (``NOT_FOUND``,
    ``ALREADY_RESTORED``, ``ID_TAKEN``, ``DUPLICATE``, ``UNKNOWN_KIND``) and
    then changes nothing.
    """
    entry = (await db.execute(select(DeletedRecord).where(DeletedRecord.id == entry_id))).scalar_one_or_none()
    if entry is None:
        raise RestoreError("NOT_FOUND", "That deleted record is no longer kept.")
    if entry.restored_at is not None:
        raise RestoreError("ALREADY_RESTORED", "This was restored already.")
    restorer = _RESTORERS.get(entry.kind)
    if restorer is None:
        raise RestoreError("UNKNOWN_KIND", f"Records of kind {entry.kind!r} cannot be restored.")
    if await _id_taken(db, entry):
        raise RestoreError(
            "ID_TAKEN",
            f"Something with the same id is in the catalog again, so {entry.name or 'it'} was not restored. Nothing was changed.",
        )
    problems = await restorer(db, entry)
    entry.restored_at = datetime.now(timezone.utc)
    await db.flush()
    return {"entry": entry_dict(entry), "problems": problems}
