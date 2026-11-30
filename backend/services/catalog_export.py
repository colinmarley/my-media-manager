"""
CSV exports of the catalog for Settings > Export (api/export.py).

UTF-8 with a byte-order mark so spreadsheet programs read the accents right, and every cell
that starts with ``=``, ``+``, ``-`` or ``@`` (or a tab or carriage return) is prefixed with
an apostrophe so a spreadsheet shows it as text instead of running it as a formula.
"""

from __future__ import annotations

import csv
import io
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

BOM = "﻿"
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")

TITLE_COLUMNS = [
    "Type", "Title", "Year", "Genres", "Rated", "Runtime", "Seasons", "IMDb ID", "TMDB ID",
    "IMDb rating", "Notes", "Added",
]
MEDIA_COLUMNS = [
    "Kind", "Title", "Format", "Disc number", "Edition", "Box or case", "Titles on it", "Barcode",
    "Region", "Condition", "Storage", "Loaned to", "Purchase date", "Added",
]


def safe_cell(value: Any) -> str:
    """The value as CSV text, defused when a spreadsheet would read it as a formula."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (list, tuple, set)):
        value = ", ".join(str(v) for v in value if v not in (None, ""))
    text = value.isoformat() if hasattr(value, "isoformat") else str(value)
    return f"'{text}" if text.startswith(_FORMULA_START) else text


def to_csv(columns: Sequence[str], rows: Iterable[Sequence[Any]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow([safe_cell(c) for c in columns])
    for row in rows:
        writer.writerow([safe_cell(v) for v in row])
    return BOM + out.getvalue()


def _year(text: Optional[str]) -> Optional[str]:
    match = re.search(r"\b(1[89]\d\d|20\d\d)\b", text or "")
    return match.group(1) if match else None


def _date(value: Any) -> Optional[str]:
    return value.date().isoformat() if hasattr(value, "date") and callable(value.date) else value


def movie_row(m: Any) -> List[Any]:
    return [
        "Movie", m.title, _year(m.release_date), m.genres or [], m.content_rating, m.runtime, None,
        m.imdb_id, m.tmdb_id, m.imdb_rating, m.notes, _date(m.created_at),
    ]


def series_row(s: Any) -> List[Any]:
    years = [y for y in (s.running_years or []) if y]
    return [
        "Series", s.title, "–".join([years[0], years[-1]]) if len(years) > 1 else (years[0] if years else None),
        s.genres or [], s.content_rating, None, s.total_seasons, s.imdb_id, s.tmdb_id, s.imdb_rating,
        s.notes, _date(s.created_at),
    ]


def _storage(row: Any) -> Optional[str]:
    parts = [p for p in (row.storage_type, row.storage_id) if p]
    return " ".join(parts) or None


_FORMAT_WORDS = {"BLURAY": "Blu-ray", "UHD_BLURAY": "4K UHD", "DVD": "DVD"}
_TAPE_WORDS = {"vhs": "VHS", "vhs_c": "VHS-C", "mini_dv": "MiniDV"}


def disc_row(d: Any, box: Optional[str], titles: List[str], loaned_to: Optional[str]) -> List[Any]:
    return [
        "Disc", d.title, _FORMAT_WORDS.get(d.format or "", d.format), d.disc_number, d.edition, box,
        titles, d.barcode, d.region_code, d.condition, _storage(d), loaned_to, d.purchase_date,
        _date(d.created_at),
    ]


def tape_row(t: Any, box: Optional[str], titles: List[str], loaned_to: Optional[str]) -> List[Any]:
    return [
        "Tape", t.title, _TAPE_WORDS.get(t.tape_type or "", t.tape_type), None, t.edition, box, titles,
        t.barcode, None, t.condition, _storage(t), loaned_to, t.purchase_date, _date(t.created_at),
    ]


async def titles_csv(db: AsyncSession) -> str:
    from db.models import Movie, Series

    movies = (await db.execute(select(Movie).order_by(Movie.title))).scalars().all()
    series = (await db.execute(select(Series).order_by(Series.title))).scalars().all()
    rows = [movie_row(m) for m in movies] + [series_row(s) for s in series]
    rows.sort(key=lambda r: (str(r[1] or "").casefold(), r[0]))
    return to_csv(TITLE_COLUMNS, rows)


async def media_csv(db: AsyncSession) -> str:
    from db.models import Disc, DiscMediaLink, DiscSet, Loan, Movie, Series, Tape, TapeMediaLink

    discs = (await db.execute(select(Disc).order_by(Disc.title, Disc.disc_number))).scalars().all()
    tapes = (await db.execute(select(Tape).order_by(Tape.title))).scalars().all()
    boxes = dict((await db.execute(select(DiscSet.id, DiscSet.title))).all())
    names: Dict[tuple, str] = {}
    for model, kind in ((Movie, "movie"), (Series, "series")):
        for media_id, title in (await db.execute(select(model.id, model.title))).all():
            names[(kind, media_id)] = title
    on_item: Dict[tuple, List[str]] = {}
    for model, kind, key in ((DiscMediaLink, "disc", "disc_id"), (TapeMediaLink, "tape", "tape_id")):
        for item_id, media_type, media_id in (
            await db.execute(select(getattr(model, key), model.media_type, model.media_id))
        ).all():
            title = names.get((media_type, media_id))
            if title:
                on_item.setdefault((kind, item_id), []).append(title)
    loans = {
        (item_type, item_id): borrower
        for item_type, item_id, borrower in (
            await db.execute(select(Loan.item_type, Loan.item_id, Loan.borrower).where(Loan.returned_on.is_(None)))
        ).all()
    }
    rows = [
        disc_row(d, boxes.get(d.set_id), sorted(on_item.get(("disc", d.id), [])), loans.get(("disc", d.id)))
        for d in discs
    ] + [
        tape_row(t, boxes.get(t.set_id), sorted(on_item.get(("tape", t.id), [])), loans.get(("tape", t.id)))
        for t in tapes
    ]
    return to_csv(MEDIA_COLUMNS, rows)
