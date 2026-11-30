"""Fill in the TMDB id of movies and series that have none (D12).

Without a TMDB id a title gets no artwork or episode data and matches worse.
For each movie or series whose ``tmdb_id`` column is empty:

1. **The record names one already** (``externalIds.tmdbId``, ``tmdbId`` or the
   stored TMDB answer): it is copied to the column. No TMDB call.
2. **It has an IMDb id**: TMDB's ``/find/{imdb_id}`` (``external_source=
   imdb_id``). One movie (or one show, for a series) found: that is the id.
3. **Otherwise**, or when the IMDb id finds nothing: ``/search/movie`` or
   ``/search/tv`` with the title and year. Accepted only when exactly one
   result has the same normalised title (case, accents and punctuation
   ignored; the original title counts too) **and** the same year. Anything
   else, no year included, is left for a person with up to five candidates.

An id is only ever written to a title that still has none when the answer
comes back (never overwritten), and not when another title of the same kind
has that TMDB id already (that is left for a person too).

What each title came to is kept in ``generic_data`` (collection
``tmdb_backfill``, one document per title), so the Settings page can list
the titles filled in and the undecided ones with their candidates, and a
person can pick a candidate or type an id (:func:`choose`). A later run skips
titles left for a person unless asked to try them again.

The run is :class:`TmdbBackfillRunner`: one at a time, in the background, on
one paced client (``episode_sync.TmdbClient``: requests spaced out, 429 and
5xx retried with backoff or Retry-After), and it can be stopped between
titles. No database connection is held while TMDB answers. The key travels
in the query string, so nothing here logs a request URL, and error texts are
the client's own sentences (which never carry the URL) passed through
``job_status.redact``.
"""

from __future__ import annotations

import asyncio
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy import or_, select

from db.models import GenericDataStore, Movie, Series
from services import episode_sync, title_edit
from services.catalog_stats import _release_year
from services.episode_sync import TmdbClient, TmdbError
from services.job_status import error_text
from utils.logging import logger

COLLECTION = "tmdb_backfill"
DOC_PREFIX = "tmdb-backfill:"
MAX_CANDIDATES = 5
OVERVIEW_CHARS = 200

KIND_MOVIE = "movie"
KIND_SERIES = "series"
MODELS = {KIND_MOVIE: Movie, KIND_SERIES: Series}

FILLED = "filled"        # found on TMDB and saved
COPIED = "copied"        # the record named it already; copied to the column
CHOSEN = "chosen"        # a person picked or typed it
UNDECIDED = "undecided"  # candidates, none certain: for a person
NOT_FOUND = "not_found"  # TMDB found nothing
FAILED = "failed"        # TMDB did not answer for this title
ALREADY_SET = "already_set"  # it got an id some other way meanwhile
GONE = "gone"            # deleted from the catalog meanwhile
SAVED = (FILLED, COPIED, CHOSEN)
FOR_A_PERSON = (UNDECIDED, NOT_FOUND)

REASONS = {
    "several_by_imdb": "The IMDb ID matches more than one TMDB entry.",
    "no_year": "The title has no year to check a match against.",
    "several_matches": "More than one TMDB entry has this title and year.",
    "no_exact_match": "No TMDB entry has exactly this title and year.",
    "nothing_found": "TMDB found nothing for this title.",
    "no_title": "The title has no name to search for.",
}
KEY_REFUSED = "refused the API key"

NO_KEY = "No TMDB key is set on the server, so TMDB IDs cannot be looked up."


class ChooseError(Exception):
    """A picked id that cannot be saved; ``status`` is the HTTP status."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------

def normalize_title(text: Any) -> str:
    """Comparison form: accents dropped, case folded, ``&`` as ``and``, punctuation as spaces."""
    if not isinstance(text, str):
        return ""
    decomposed = unicodedata.normalize("NFKD", text)
    plain = "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()
    plain = plain.replace("&", " and ")
    plain = re.sub(r"[^\w]+", " ", plain).replace("_", " ")
    return " ".join(plain.split())


def year_of(value: Any) -> Optional[int]:
    match = re.match(r"\s*(\d{4})", value) if isinstance(value, str) else None
    return int(match.group(1)) if match else None


@dataclass
class Title:
    kind: str
    id: str
    title: str
    year: Optional[int]
    imdb_id: Optional[str]
    record_tmdb: Optional[str]

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.id}"


def _has_id(value: Any) -> bool:
    return value is not None and str(value).strip() != ""


def title_of(kind: str, row: Any) -> Title:
    record = row.raw_data if isinstance(row.raw_data, dict) else {}
    column_imdb = row.imdb_id.strip() if isinstance(row.imdb_id, str) else None
    imdb_id = column_imdb if column_imdb and re.fullmatch(r"tt\d{7,9}", column_imdb) else title_edit.imdb_of(record)
    return Title(
        kind=kind, id=row.id, title=(row.title or record.get("title") or "").strip(),
        year=_release_year(row), imdb_id=imdb_id, record_tmdb=title_edit.tmdb_of(record),
    )


async def missing_titles(db: Any) -> List[Title]:
    """Every movie and series whose ``tmdb_id`` column is empty, by title."""
    titles: List[Title] = []
    for kind, model in MODELS.items():
        rows = (await db.execute(
            select(model).where(or_(model.tmdb_id.is_(None), model.tmdb_id == ""))
        )).scalars().all()
        titles.extend(title_of(kind, row) for row in rows if not _has_id(row.tmdb_id))
    titles.sort(key=lambda t: (t.title.casefold(), t.kind, t.id))
    return titles


def _candidate(kind: str, item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not isinstance(item, dict) or item.get("id") is None:
        return None
    name = item.get("title") if kind == KIND_MOVIE else item.get("name")
    original = item.get("original_title") if kind == KIND_MOVIE else item.get("original_name")
    when = item.get("release_date") if kind == KIND_MOVIE else item.get("first_air_date")
    overview = item.get("overview") if isinstance(item.get("overview"), str) else ""
    return {
        "tmdbId": str(item["id"]),
        "title": name or original or "",
        "originalTitle": original if original and original != name else None,
        "year": year_of(when),
        "overview": overview[:OVERVIEW_CHARS] or None,
    }


def _candidates(kind: str, results: Any) -> List[Dict[str, Any]]:
    seen, out = set(), []
    for item in results if isinstance(results, list) else []:
        candidate = _candidate(kind, item)
        if candidate and candidate["tmdbId"] not in seen:
            seen.add(candidate["tmdbId"])
            out.append(candidate)
    return out


def exact_matches(title: Title, candidates: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Candidates with the same normalised title (or original title) and the same year."""
    wanted = normalize_title(title.title)
    if not wanted or title.year is None:
        return []
    return [
        c for c in candidates
        if c["year"] == title.year
        and wanted in (normalize_title(c["title"]), normalize_title(c.get("originalTitle")))
    ]


def _outcome(outcome: str, *, method: Optional[str] = None, tmdb_id: Optional[str] = None,
             candidates: Optional[List[Dict[str, Any]]] = None, reason: Optional[str] = None) -> Dict[str, Any]:
    return {
        "outcome": outcome,
        "method": method,
        "tmdbId": tmdb_id,
        "candidates": (candidates or [])[:MAX_CANDIDATES],
        "reason": REASONS.get(reason, reason) if reason else None,
    }


async def _search(client: TmdbClient, title: Title, with_year: bool) -> List[Dict[str, Any]]:
    path = "/search/movie" if title.kind == KIND_MOVIE else "/search/tv"
    params: Dict[str, Any] = {"query": title.title, "include_adult": "false"}
    if with_year and title.year is not None:
        params["year" if title.kind == KIND_MOVIE else "first_air_date_year"] = title.year
    found = await client.get(path, **params)
    return _candidates(title.kind, (found or {}).get("results"))


async def resolve(client: TmdbClient, title: Title) -> Dict[str, Any]:
    """What TMDB says this title's id is: an outcome dict. Raises TmdbError when TMDB fails."""
    if title.record_tmdb:
        return _outcome(COPIED, method="record", tmdb_id=title.record_tmdb)

    if title.imdb_id:
        found = await client.get(f"/find/{title.imdb_id}", external_source="imdb_id")
        key = "movie_results" if title.kind == KIND_MOVIE else "tv_results"
        by_imdb = _candidates(title.kind, (found or {}).get(key))
        if len(by_imdb) == 1:
            return _outcome(FILLED, method="imdb", tmdb_id=by_imdb[0]["tmdbId"])
        if len(by_imdb) > 1:
            return _outcome(UNDECIDED, method="imdb", candidates=by_imdb, reason="several_by_imdb")

    if not title.title:
        return _outcome(NOT_FOUND, reason="no_title")
    results = await _search(client, title, with_year=True)
    matches = exact_matches(title, results)
    if len(matches) == 1:
        return _outcome(FILLED, method="search", tmdb_id=matches[0]["tmdbId"], candidates=matches)
    if len(matches) > 1:
        return _outcome(UNDECIDED, method="search", candidates=matches, reason="several_matches")
    if title.year is None:
        return _outcome(UNDECIDED if results else NOT_FOUND, method="search", candidates=results,
                        reason="no_year" if results else "nothing_found")
    # The year may be off by one or missing on TMDB: a search without it gives a person candidates.
    wider = await _search(client, title, with_year=False)
    combined = results + [c for c in wider if c["tmdbId"] not in {r["tmdbId"] for r in results}]
    if not combined:
        return _outcome(NOT_FOUND, method="search", reason="nothing_found")
    return _outcome(UNDECIDED, method="search", candidates=combined, reason="no_exact_match")


# ---------------------------------------------------------------------------
# Saving
# ---------------------------------------------------------------------------

async def apply_tmdb_id(db: Any, kind: str, record_id: str, tmdb_id: str) -> Optional[tuple[str, str]]:
    """Set the id on a title that has none.

    None when saved (or it has this very id already), else ``(outcome, why
    not)``: ``gone``, ``already_set`` (an id it has is never replaced) or
    ``undecided`` (another title has this id).
    """
    model = MODELS[kind]
    row = (await db.execute(select(model).where(model.id == record_id))).scalar_one_or_none()
    if row is None:
        return GONE, "This title is no longer in the catalog."
    if _has_id(row.tmdb_id):
        if str(row.tmdb_id).strip() == tmdb_id:
            return None
        return ALREADY_SET, "It has a TMDB ID already, which was kept."
    record_tmdb = title_edit.tmdb_of(row.raw_data if isinstance(row.raw_data, dict) else {})
    if record_tmdb and record_tmdb != tmdb_id:
        return ALREADY_SET, "Its record names another TMDB ID already, which was kept."
    clash = (await db.execute(
        select(model).where(model.tmdb_id == tmdb_id, model.id != record_id).limit(1)
    )).scalar_one_or_none()
    if clash is not None:
        return UNDECIDED, f"{clash.title} has this TMDB ID already."
    row.tmdb_id = tmdb_id
    record = dict(row.raw_data or {})
    title_edit._set_tmdb(record, tmdb_id)  # externalIds.tmdbId too, so a later Edit save keeps it
    row.raw_data = record
    return None


def _doc_id(kind: str, record_id: str) -> str:
    return f"{DOC_PREFIX}{kind}:{record_id}"


async def _result_doc(db: Any, kind: str, record_id: str) -> Optional[GenericDataStore]:
    return (await db.execute(select(GenericDataStore).where(
        GenericDataStore.collection == COLLECTION, GenericDataStore.id == _doc_id(kind, record_id),
    ))).scalar_one_or_none()


async def save_result(db: Any, title: Title, result: Dict[str, Any]) -> Dict[str, Any]:
    data = {
        "kind": title.kind,
        "id": title.id,
        "title": title.title,
        "year": title.year,
        "imdbId": title.imdb_id,
        **result,
        "at": datetime.now(timezone.utc).isoformat(),
    }
    doc = await _result_doc(db, title.kind, title.id)
    if doc is None:
        db.add(GenericDataStore(id=_doc_id(title.kind, title.id), collection=COLLECTION, data=data))
    else:
        doc.data = data  # a new dict, so the JSON column sees the change
    return data


async def load_results(db: Any) -> Dict[str, Dict[str, Any]]:
    rows = (await db.execute(
        select(GenericDataStore).where(GenericDataStore.collection == COLLECTION)
    )).scalars().all()
    out = {}
    for row in rows:
        data = row.data if isinstance(row.data, dict) else {}
        if data.get("kind") and data.get("id"):
            out[f"{data['kind']}:{data['id']}"] = data
    return out


async def list_results(db: Any) -> Dict[str, List[Dict[str, Any]]]:
    """``{saved, forPerson, other}``: what runs (and people) recorded, by title."""
    results = sorted((await load_results(db)).values(), key=lambda d: (str(d.get("title") or "").casefold(), d["id"]))
    return {
        "saved": [d for d in results if d.get("outcome") in SAVED],
        "forPerson": [d for d in results if d.get("outcome") in FOR_A_PERSON],
        "other": [d for d in results if d.get("outcome") not in SAVED + FOR_A_PERSON],
    }


async def choose(db: Any, kind: str, record_id: str, tmdb_id: Any) -> Dict[str, Any]:
    """A person's pick for one title: saved like a found id (never over an existing one). Flushes; the caller commits."""
    if kind not in MODELS:
        raise ChooseError(404, "Only movies and series have a TMDB ID.")
    try:
        edit = title_edit.validate(kind, {"tmdbId": tmdb_id})
    except title_edit.EditError as exc:
        raise ChooseError(422, exc.message) from None
    if not edit.tmdb_id:
        raise ChooseError(422, "Enter a TMDB ID, for example 278.")
    model = MODELS[kind]
    row = (await db.execute(select(model).where(model.id == record_id))).scalar_one_or_none()
    if row is None:
        raise ChooseError(404, "This title is no longer in the catalog.")
    problem = await apply_tmdb_id(db, kind, record_id, edit.tmdb_id)
    if problem:
        raise ChooseError(404 if problem[0] == GONE else 409, problem[1])
    previous = await _result_doc(db, kind, record_id)
    kept = dict(previous.data) if previous is not None and isinstance(previous.data, dict) else {}
    result = await save_result(db, title_of(kind, row), {
        "outcome": CHOSEN, "method": "person", "tmdbId": edit.tmdb_id,
        "candidates": kept.get("candidates") or [], "reason": None,
    })
    await db.flush()
    return result


async def preview(db: Any) -> Dict[str, Any]:
    """How many titles a run would look at, and how. No TMDB calls, nothing saved."""
    titles = await missing_titles(db)
    earlier = await load_results(db)
    left = [t for t in titles if earlier.get(t.key, {}).get("outcome") in FOR_A_PERSON]
    todo = [t for t in titles if t not in left]
    return {
        "missing": len(titles),
        "movies": sum(1 for t in titles if t.kind == KIND_MOVIE),
        "series": sum(1 for t in titles if t.kind == KIND_SERIES),
        "toCheck": len(todo),
        "fromRecord": sum(1 for t in todo if t.record_tmdb),
        "byImdb": sum(1 for t in todo if not t.record_tmdb and t.imdb_id),
        "byTitle": sum(1 for t in todo if not t.record_tmdb and not t.imdb_id),
        "withoutYear": sum(1 for t in todo if not t.record_tmdb and not t.imdb_id and t.year is None),
        "leftForPerson": len(left),
        "tmdbConfigured": episode_sync.tmdb_configured(),
    }


# ---------------------------------------------------------------------------
# The background run
# ---------------------------------------------------------------------------

class TmdbBackfillRunner:
    """Looks up every title without a TMDB id, one after another. One run at a time."""

    COUNTERS = ("filled", "copied", "undecided", "notFound", "failed", "alreadySet")
    _COUNTER_OF = {
        FILLED: "filled", COPIED: "copied", UNDECIDED: "undecided",
        NOT_FOUND: "notFound", FAILED: "failed", ALREADY_SET: "alreadySet", GONE: "alreadySet",
    }

    def __init__(
        self,
        session_factory: Optional[Callable[[], Any]] = None,
        client_factory: Optional[Callable[[], Optional[TmdbClient]]] = None,
    ) -> None:
        self.session_factory = session_factory
        self.client_factory = client_factory
        self._task: Optional[asyncio.Task] = None
        self._stop = False
        self._status: Dict[str, Any] = self._blank("idle")

    @classmethod
    def _blank(cls, state: str) -> Dict[str, Any]:
        return {
            "state": state, "total": 0, "done": 0, **{name: 0 for name in cls.COUNTERS},
            "skippedEarlier": 0, "retry": False, "current": None,
            "startedAt": None, "finishedAt": None, "error": None,
        }

    @property
    def running(self) -> bool:
        return self._status["state"] == "running"

    def status(self) -> Dict[str, Any]:
        return dict(self._status)

    def _sessions(self) -> Callable[[], Any]:
        if self.session_factory is not None:
            return self.session_factory
        from db.database import AsyncSessionLocal
        return AsyncSessionLocal

    def _client(self) -> Optional[TmdbClient]:
        return (self.client_factory or episode_sync.open_client)()

    def start(self, retry: bool = False) -> bool:
        """Start a run in the background; False when one is running already."""
        if self.running:
            return False
        self._stop = False
        self._status = self._blank("running")
        self._status["retry"] = bool(retry)
        self._status["startedAt"] = datetime.now(timezone.utc).isoformat()
        self._task = asyncio.create_task(self._run(retry))
        return True

    def stop(self) -> bool:
        """Ask a running run to stop after the title it is on; False when none is running."""
        if not self.running:
            return False
        self._stop = True
        return True

    async def wait(self) -> None:
        if self._task is not None:
            await self._task

    async def _run(self, retry: bool) -> None:
        status = self._status
        client = None
        try:
            client = self._client()
            if client is None:
                raise TmdbError(NO_KEY)
            sessions = self._sessions()
            async with sessions() as db:
                titles = await missing_titles(db)
                earlier = await load_results(db)
            todo = [t for t in titles if retry or earlier.get(t.key, {}).get("outcome") not in FOR_A_PERSON]
            status["skippedEarlier"] = len(titles) - len(todo)
            status["total"] = len(todo)
            for title in todo:
                if self._stop:
                    status["state"] = "stopped"
                    break
                status["current"] = title.title or title.id
                try:
                    result = await resolve(client, title)
                except TmdbError as exc:
                    if KEY_REFUSED in str(exc):
                        raise
                    result = _outcome(FAILED, reason=error_text(exc))
                async with sessions() as db:
                    if result["outcome"] in (FILLED, COPIED):
                        problem = await apply_tmdb_id(db, title.kind, title.id, result["tmdbId"])
                        if problem:
                            result = {**result, "outcome": problem[0], "reason": problem[1],
                                      "candidates": result["candidates"] or [
                                          {"tmdbId": result["tmdbId"], "title": title.title, "originalTitle": None,
                                           "year": title.year, "overview": None}
                                      ]}
                    await save_result(db, title, result)
                    await db.commit()
                status[self._COUNTER_OF[result["outcome"]]] += 1
                status["done"] += 1
            else:
                status["state"] = "done"
            logger.info(
                "TMDB ID fill-in finished",
                state=status["state"], done=status["done"], total=status["total"],
                **{name: status[name] for name in self.COUNTERS},
            )
        except Exception as exc:  # pylint: disable=broad-except
            status["state"] = "failed"
            status["error"] = error_text(exc)
            logger.warning("TMDB ID fill-in failed", error=status["error"])
        finally:
            status["current"] = None
            status["finishedAt"] = datetime.now(timezone.utc).isoformat()
            if client is not None:
                await client.aclose()
            if status["filled"] or status["copied"]:
                try:
                    from services import attention_service
                    attention_service.invalidate_summary()
                except Exception:  # pylint: disable=broad-except
                    pass


runner = TmdbBackfillRunner()
