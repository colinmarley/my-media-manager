"""Seasons and episodes of a series, from TMDB, and which of them have a file.

Sync (``sync_series``)
    1. TMDB id: the series' ``tmdb_id`` column (or the id in its catalog
       document), else looked up from its IMDb id with TMDB's ``/find``. A
       stored id TMDB does not know falls back to the IMDb lookup. The id that
       worked is stored on the series (column and ``externalIds.tmdbId`` of the
       document, so a later Edit save keeps it).
    2. ``/tv/{id}`` lists the seasons (season 0 = specials), then one
       ``/tv/{id}/season/{n}`` call per season gives its episodes.
    3. Rows are upserted by number (unique per series / per season), so a
       re-run updates titles, overviews and air dates and adds new episodes.

    What a re-sync removes: an episode TMDB no longer lists, and a season TMDB
    no longer lists, but only when no file is linked to it. Episodes with a
    file are kept even if TMDB dropped them. A season whose fetch failed is
    left exactly as it was (its rows are neither updated nor removed), and the
    other seasons are still saved; the result names the failed seasons.
    Nothing in the app edits episode rows yet, so nothing a person typed can
    be lost; ``notes`` is never written here.

Files (``recompute_series_files``)
    An episode has a file when an available ``media_files`` row of the series
    with role ``episode`` has its season and episode number. A multi-episode
    file (``S01E01-E02``: the ingest stores ``episode_end_number``) counts for
    every episode in its range. ``episodes.has_file`` / ``file_count`` /
    ``file_id`` and the season roll-ups are stored copies, rewritten by this
    function; the read (``series_episodes``) and the To-Do list's
    ``missing_episodes`` work them out live from the files, so they are right
    even before the next recompute. Besides a sync, ``refresh_series_files``
    (best effort, per affected series) runs it after ingest organizes a file,
    after the library check links, moves or marks files missing, after a
    reset back to ingest, and after a library move links files by IMDb id.

Requests are spaced ``MIN_INTERVAL`` apart per client; 429 / 5xx / timeouts
are retried ``MAX_RETRIES`` times with backoff (or the server's Retry-After).
"""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Optional, Tuple

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from config.settings import settings
from db.models import Episode, MediaFile, Season, Series
from services import title_edit
from utils.logging import logger

TMDB_BASE_URL = "https://api.themoviedb.org/3"
TMDB_IMAGE_BASE = "https://image.tmdb.org/t/p"
REQUEST_TIMEOUT = 10.0
MIN_INTERVAL = 0.25  # seconds between requests: 4 a second, far under TMDB's limit
MAX_RETRIES = 3
BACKOFF_SECONDS = 1.0
MAX_WAIT_SECONDS = 30.0
_IMDB_RE = re.compile(r"tt\d{7,9}")
MAX_EPISODE_SPAN = 50  # a file "E01-E99" is more likely a misparse than 99 episodes

SKIP_MESSAGES = {
    "no_ids": "This series has no TMDB or IMDb ID. Add one with Edit, then fetch again.",
    "no_tmdb_match": "TMDB has no show for this series' IMDb ID.",
    "tmdb_not_found": "TMDB has no show with this series' TMDB ID.",
}


class TmdbError(Exception):
    """TMDB could not be reached, or kept failing after the retries."""


class SyncBusy(Exception):
    """The series is being fetched already."""


# ---------------------------------------------------------------------------
# TMDB client
# ---------------------------------------------------------------------------

def _retry_after(response: httpx.Response) -> Optional[float]:
    value = response.headers.get("Retry-After")
    try:
        return max(0.0, float(value)) if value is not None else None
    except ValueError:
        return None


class TmdbClient:
    """Paced, retrying GETs against TMDB's v3 API. ``get`` returns None for a 404.

    Error messages never include the request URL (it carries the key).
    """

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = TMDB_BASE_URL,
        transport: Optional[httpx.AsyncBaseTransport] = None,
        min_interval: float = MIN_INTERVAL,
        max_retries: int = MAX_RETRIES,
        backoff: float = BACKOFF_SECONDS,
        timeout: float = REQUEST_TIMEOUT,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.api_key = api_key
        self.min_interval = min_interval
        self.max_retries = max_retries
        self.backoff = backoff
        self.sleep = sleep
        self.clock = clock
        self.requests = 0
        self._last: Optional[float] = None
        self._http = httpx.AsyncClient(base_url=base_url, timeout=timeout, transport=transport)

    async def __aenter__(self) -> "TmdbClient":
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _pace(self) -> None:
        if self._last is not None:
            wait = self.min_interval - (self.clock() - self._last)
            if wait > 0:
                await self.sleep(wait)
        self._last = self.clock()

    async def get(self, path: str, **params: Any) -> Optional[Dict[str, Any]]:
        attempt = 0
        while True:
            await self._pace()
            self.requests += 1
            retry_after: Optional[float] = None
            try:
                response = await self._http.get(path, params={"api_key": self.api_key, **params})
            except httpx.TransportError as exc:
                error = f"TMDB did not answer ({type(exc).__name__})"
            else:
                status = response.status_code
                if status == 404:
                    return None
                if status < 400:
                    try:
                        body = response.json()
                    except ValueError:
                        raise TmdbError("TMDB sent a reply that is not JSON") from None
                    return body if isinstance(body, dict) else {}
                if status in (401, 403):
                    raise TmdbError(f"TMDB refused the API key ({status})")
                if status != 429 and status < 500:
                    raise TmdbError(f"TMDB answered {status}")
                error = "TMDB is rate limiting requests (429)" if status == 429 else f"TMDB answered {status}"
                retry_after = _retry_after(response)
            if attempt >= self.max_retries:
                raise TmdbError(f"{error}; gave up after {attempt + 1} tries")
            delay = retry_after if retry_after is not None else self.backoff * (2 ** attempt)
            await self.sleep(min(delay, MAX_WAIT_SECONDS))
            attempt += 1


def open_client() -> Optional[TmdbClient]:
    """A client with the configured key, or None when no TMDB key is set. Tests replace this."""
    key = settings.tmdb_api_key
    return TmdbClient(key) if key else None


def tmdb_configured() -> bool:
    return bool(settings.tmdb_api_key)


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class EpisodeFile:
    id: str
    season_number: int
    episodes: Tuple[int, ...]
    file_size: int


def covered_episodes(start: int, end: Optional[int]) -> Tuple[int, ...]:
    """The episode numbers a file holds: its range for a multi-episode file, else just its own."""
    if end is None or end <= start or end - start > MAX_EPISODE_SPAN:
        return (start,)
    return tuple(range(start, end + 1))


async def episode_files(db: AsyncSession, series_id: str) -> List[EpisodeFile]:
    rows = (await db.execute(
        select(
            MediaFile.id, MediaFile.season_number, MediaFile.episode_number,
            MediaFile.episode_end_number, MediaFile.file_size,
        )
        .where(
            MediaFile.series_id == series_id,
            MediaFile.role == "episode",
            MediaFile.is_available.isnot(False),
            MediaFile.season_number.isnot(None),
            MediaFile.episode_number.isnot(None),
        )
        .order_by(MediaFile.file_path)
    )).all()
    return [
        EpisodeFile(row.id, row.season_number, covered_episodes(row.episode_number, row.episode_end_number), row.file_size or 0)
        for row in rows
    ]


def files_by_episode(files: List[EpisodeFile]) -> Dict[Tuple[int, int], List[str]]:
    found: Dict[Tuple[int, int], List[str]] = {}
    for file in files:
        for number in file.episodes:
            found.setdefault((file.season_number, number), []).append(file.id)
    return found


async def recompute_series_files(db: AsyncSession, series_id: str) -> Dict[str, int]:
    """Rewrite the stored file columns of a series' episodes and seasons from its files.

    Call after files of the series change. Flushes; the caller commits.
    Returns ``{episodes, withFiles, unmatchedFiles}``.
    """
    files = await episode_files(db, series_id)
    by_episode = files_by_episode(files)
    seasons = (await db.execute(select(Season).where(Season.series_id == series_id))).scalars().all()
    episodes = (await db.execute(select(Episode).where(Episode.series_id == series_id))).scalars().all()

    known = {(ep.season_number, ep.episode_number) for ep in episodes}
    per_season: Dict[int, List[Episode]] = {}
    for ep in episodes:
        ids = by_episode.get((ep.season_number, ep.episode_number), [])
        _set(ep, has_file=bool(ids), file_count=len(ids), file_id=ids[0] if ids else None)
        per_season.setdefault(ep.season_number, []).append(ep)

    for season in seasons:
        eps = per_season.get(season.season_number, [])
        season_files = [f for f in files if f.season_number == season.season_number]
        aired = sorted(ep.air_date for ep in eps if ep.air_date)
        _set(
            season,
            total_episodes=len(eps),
            episodes_with_files=sum(1 for ep in eps if ep.has_file),
            total_files=len(season_files),
            total_file_size=sum(f.file_size for f in season_files),
            last_aired=aired[-1] if aired else None,
        )
    await db.flush()
    unmatched = sum(1 for f in files if not any((f.season_number, n) in known for n in f.episodes))
    return {
        "episodes": len(episodes),
        "withFiles": sum(1 for ep in episodes if ep.has_file),
        "unmatchedFiles": unmatched,
    }


async def refresh_series_files(db: AsyncSession, series_ids: Iterable[Optional[str]]) -> int:
    """Best-effort :func:`recompute_series_files` for the given series, after their files changed.

    Only series with episodes catalogued are recomputed (one query finds
    them), each in its own SAVEPOINT, so a failure rolls back only that
    recompute and is logged: it never raises and never fails the caller's
    write. Flushes; the caller commits. Returns how many series were rewritten.
    The To-Do list does not depend on this (it works out missing episodes from
    the files live); it keeps the stored copies honest for anything else.
    """
    from services.media_file_index import savepoint

    ids = sorted({sid for sid in series_ids if sid})
    if not ids:
        return 0
    try:
        async with savepoint(db):
            rows = (await db.execute(select(Episode.series_id).where(Episode.series_id.in_(ids)).distinct())).all()
    except Exception as exc:  # pylint: disable=broad-except
        logger.warning("Could not look up series to refresh episode files", error=str(exc))
        return 0
    done = 0
    for (series_id,) in rows:
        try:
            async with savepoint(db):
                await recompute_series_files(db, series_id)
            done += 1
        except Exception as exc:  # pylint: disable=broad-except
            logger.warning("Could not refresh a series' episode files", series_id=series_id, error=str(exc))
    return done


async def refresh_series_files_in_new_session(session_factory: Callable[[], Any], series_ids: Iterable[Optional[str]]) -> int:
    """:func:`refresh_series_files` in a session of its own, committed; never raises."""
    ids = sorted({sid for sid in series_ids if sid})
    if not ids:
        return 0
    try:
        async with session_factory() as db:
            done = await refresh_series_files(db, ids)
            await db.commit()
            return done
    except Exception as exc:  # pylint: disable=broad-except
        logger.warning("Could not refresh episode files", series=len(ids), error=str(exc))
        return 0


def _set(row: Any, **values: Any) -> bool:
    """Assign only what differs; True when anything did."""
    changed = False
    for key, value in values.items():
        if getattr(row, key) != value:
            setattr(row, key, value)
            changed = True
    return changed


# ---------------------------------------------------------------------------
# Air dates
# ---------------------------------------------------------------------------

def parse_day(value: Any) -> Optional[date]:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None


def today() -> date:
    return date.today()


def episode_state(has_file: bool, air_date: Optional[str], on: Optional[date] = None) -> str:
    """``have``; ``missing`` (aired before today, no file); ``upcoming`` (airs today or later, or no date yet)."""
    if has_file:
        return "have"
    aired = parse_day(air_date)
    if aired is None or aired >= (on or today()):
        return "upcoming"
    return "missing"


# ---------------------------------------------------------------------------
# Sync
# ---------------------------------------------------------------------------

def _image(path: Any, size: str) -> Optional[str]:
    return f"{TMDB_IMAGE_BASE}/{size}{path}" if isinstance(path, str) and path else None


def _text(value: Any) -> Optional[str]:
    return value.strip() or None if isinstance(value, str) else None


def series_ids(series: Series) -> Tuple[Optional[str], Optional[str]]:
    """``(tmdb_id, imdb_id)`` from the columns, else from the catalog document."""
    record = series.raw_data if isinstance(series.raw_data, dict) else {}
    column_tmdb = _text(series.tmdb_id)
    column_imdb = _text(series.imdb_id)
    # Only well-formed ids go into a TMDB URL.
    tmdb_id = (column_tmdb if column_tmdb and column_tmdb.isdigit() else None) or title_edit.tmdb_of(record)
    imdb_id = (column_imdb if column_imdb and _IMDB_RE.fullmatch(column_imdb) else None) or title_edit.imdb_of(record)
    return tmdb_id, imdb_id


async def resolve_show(
    client: TmdbClient, tmdb_id: Optional[str], imdb_id: Optional[str],
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """``(show, None)`` or ``(None, skip reason)``. Raises TmdbError when TMDB fails."""
    if tmdb_id:
        show = await client.get(f"/tv/{tmdb_id}")
        if show and show.get("id") is not None:
            return show, None
    if imdb_id:
        found = await client.get(f"/find/{imdb_id}", external_source="imdb_id")
        results = (found or {}).get("tv_results") or []
        candidate = str(results[0]["id"]) if results and results[0].get("id") is not None else None
        if candidate and candidate != tmdb_id:
            show = await client.get(f"/tv/{candidate}")
            if show and show.get("id") is not None:
                return show, None
    return None, ("tmdb_not_found" if tmdb_id else "no_tmdb_match")


_in_progress: set[str] = set()


def busy_series() -> set[str]:
    return set(_in_progress)


def _skipped(series_id: str, reason: str) -> Dict[str, Any]:
    return {"seriesId": series_id, "status": "skipped", "reason": reason, "message": SKIP_MESSAGES[reason]}


async def sync_series(db: AsyncSession, series_id: str, client: TmdbClient) -> Dict[str, Any]:
    """Fetch one series' seasons and episodes from TMDB and save them.

    Returns ``{status: "synced", tmdbId, seasons, episodes, added, updated,
    removed, withFiles, missing, upcoming, unmatchedFiles, failedSeasons}`` or
    ``{status: "skipped", reason, message}``. Raises LookupError for an unknown
    series, SyncBusy when it is being fetched already, TmdbError when TMDB
    fails for the show itself.
    """
    if series_id in _in_progress:
        raise SyncBusy(series_id)
    _in_progress.add(series_id)
    try:
        return await _sync_series(db, series_id, client)
    finally:
        _in_progress.discard(series_id)


async def _sync_series(db: AsyncSession, series_id: str, client: TmdbClient) -> Dict[str, Any]:
    series = await db.get(Series, series_id)
    if series is None:
        raise LookupError(series_id)
    tmdb_id, imdb_id = series_ids(series)
    if not tmdb_id and not imdb_id:
        return _skipped(series_id, "no_ids")
    # Do not hold a connection open while TMDB answers.
    await db.commit()

    show, reason = await resolve_show(client, tmdb_id, imdb_id)
    if show is None:
        logger.info("Episode sync skipped", series_id=series_id, reason=reason)
        return _skipped(series_id, reason)
    show_id = str(show["id"])

    listed: Dict[int, Dict[str, Any]] = {}
    for summary in show.get("seasons") or []:
        number = summary.get("season_number") if isinstance(summary, dict) else None
        if isinstance(number, int) and number >= 0:
            listed[number] = summary
    payloads: Dict[int, Dict[str, Any]] = {}
    failed: List[Dict[str, Any]] = []
    for number in sorted(listed):
        try:
            data = await client.get(f"/tv/{show_id}/season/{number}")
        except TmdbError as exc:
            failed.append({"seasonNumber": number, "error": str(exc)})
            continue
        if data is None:
            failed.append({"seasonNumber": number, "error": "TMDB has no details for this season"})
            continue
        payloads[number] = data

    series = await db.get(Series, series_id)
    if series is None:
        raise LookupError(series_id)
    counts = await _apply(db, series, listed, payloads)
    _store_tmdb_id(series, show_id)
    series.episodes_synced_at = datetime.now(timezone.utc)
    files = await recompute_series_files(db, series_id)
    await db.commit()
    _invalidate_todo_summary()  # new or changed episodes change the missing_episodes items

    totals = (await series_episodes(db, series))["totals"]
    result = {
        "seriesId": series_id,
        "status": "synced",
        "tmdbId": show_id,
        "seasons": len(listed),
        "episodes": totals["episodes"],
        **counts,
        "withFiles": totals["have"],
        "missing": totals["missing"],
        "upcoming": totals["upcoming"],
        "unmatchedFiles": files["unmatchedFiles"],
        "failedSeasons": failed,
    }
    logger.info("Episode sync done", **{k: v for k, v in result.items() if k != "failedSeasons"}, failed_seasons=len(failed))
    return result


def _invalidate_todo_summary() -> None:
    try:
        from services import attention_service
        attention_service.invalidate_summary()
    except Exception:  # pylint: disable=broad-except
        logger.warning("Could not invalidate the To-Do summary after an episode sync")


def _store_tmdb_id(series: Series, show_id: str) -> None:
    if series.tmdb_id != show_id:
        series.tmdb_id = show_id
    record = dict(series.raw_data or {})
    external = dict(record.get("externalIds") or {}) if isinstance(record.get("externalIds"), dict) else {}
    if str(external.get("tmdbId") or "") != show_id:
        external["tmdbId"] = show_id
        record["externalIds"] = external
        series.raw_data = record


def _episode_values(ep: Dict[str, Any]) -> Dict[str, Any]:
    runtime = ep.get("runtime")
    return {
        "title": _text(ep.get("name")),
        "overview": _text(ep.get("overview")),
        "air_date": _text(ep.get("air_date")),
        "runtime": runtime if isinstance(runtime, int) and runtime > 0 else None,
        "tmdb_id": str(ep["id"]) if ep.get("id") is not None else None,
        "still_image": _image(ep.get("still_path"), "w300"),
    }


async def _apply(
    db: AsyncSession,
    series: Series,
    listed: Dict[int, Dict[str, Any]],
    payloads: Dict[int, Dict[str, Any]],
) -> Dict[str, int]:
    seasons = {
        s.season_number: s
        for s in (await db.execute(select(Season).where(Season.series_id == series.id))).scalars().all()
    }
    episodes: Dict[Tuple[int, int], Episode] = {
        (e.season_number, e.episode_number): e
        for e in (await db.execute(select(Episode).where(Episode.series_id == series.id))).scalars().all()
    }
    with_file = files_by_episode(await episode_files(db, series.id))
    added = updated = removed = 0

    for number, summary in sorted(listed.items()):
        season = seasons.get(number)
        if season is None:
            season = Season(id=str(uuid.uuid4()), series_id=series.id, series_title=series.title, season_number=number)
            db.add(season)
            await db.flush()  # no ORM relationship orders the inserts: the season goes first
            seasons[number] = season
        first_aired = _text(summary.get("air_date"))
        aired = parse_day(first_aired)
        _set(
            season,
            series_title=series.title,
            season_name=_text(summary.get("name")),
            overview=_text(summary.get("overview")),
            first_aired=first_aired,
            release_year=aired.year if aired else None,
            poster_image=_image(summary.get("poster_path"), "w342"),
        )
        payload = payloads.get(number)
        if payload is None:
            continue  # this season failed: keep what it had
        seen: set[int] = set()
        for ep in payload.get("episodes") or []:
            ep_number = ep.get("episode_number") if isinstance(ep, dict) else None
            if not isinstance(ep_number, int) or ep_number in seen:
                continue
            seen.add(ep_number)
            values = _episode_values(ep)
            row = episodes.get((number, ep_number))
            if row is None:
                row = Episode(
                    id=str(uuid.uuid4()), series_id=series.id, season_id=season.id, series_title=series.title,
                    season_number=number, episode_number=ep_number, has_file=False, file_count=0, **values,
                )
                db.add(row)
                episodes[(number, ep_number)] = row
                added += 1
            elif _set(row, **values):
                updated += 1
            _set(row, series_title=series.title, season_id=season.id)
        for (s_number, e_number), row in list(episodes.items()):
            if s_number == number and e_number not in seen and not with_file.get((s_number, e_number)):
                await db.delete(row)
                del episodes[(s_number, e_number)]
                removed += 1

    # Seasons TMDB no longer lists: drop their episodes without a file, then the season if empty.
    gone = [number for number in seasons if number not in listed]
    for number in gone:
        for (s_number, e_number), row in list(episodes.items()):
            if s_number == number and not with_file.get((s_number, e_number)):
                await db.delete(row)
                del episodes[(s_number, e_number)]
                removed += 1
    await db.flush()
    for number in gone:
        if not any(s_number == number for s_number, _ in episodes):
            await db.delete(seasons.pop(number))
    await db.flush()
    return {"added": added, "updated": updated, "removed": removed}


# ---------------------------------------------------------------------------
# Read
# ---------------------------------------------------------------------------

async def find_series(db: AsyncSession, series_id: str) -> Optional[Series]:
    """By id, else by IMDb id (title pages are addressed by either)."""
    row = await db.get(Series, series_id)
    if row is not None:
        return row
    return (await db.execute(
        select(Series).where(Series.imdb_id == series_id).order_by(Series.title).limit(1)
    )).scalar_one_or_none()


async def series_episodes(db: AsyncSession, series: Series) -> Dict[str, Any]:
    """Seasons with their episodes and a have / missing / upcoming state each; file links are live."""
    by_episode = files_by_episode(await episode_files(db, series.id))
    seasons = (await db.execute(
        select(Season).where(Season.series_id == series.id).order_by(Season.season_number)
    )).scalars().all()
    episodes = (await db.execute(
        select(Episode).where(Episode.series_id == series.id).order_by(Episode.season_number, Episode.episode_number)
    )).scalars().all()
    on = today()
    per_season: Dict[int, List[Dict[str, Any]]] = {}
    for ep in episodes:
        ids = by_episode.get((ep.season_number, ep.episode_number), [])
        per_season.setdefault(ep.season_number, []).append({
            "id": ep.id,
            "seasonNumber": ep.season_number,
            "episodeNumber": ep.episode_number,
            "title": ep.title,
            "airDate": ep.air_date,
            "runtime": ep.runtime,
            "overview": ep.overview,
            "hasFile": bool(ids),
            "fileCount": len(ids),
            "fileIds": ids,
            "state": episode_state(bool(ids), ep.air_date, on),
        })
    totals = {"episodes": 0, "have": 0, "missing": 0, "upcoming": 0}
    out_seasons = []
    for season in seasons:
        eps = per_season.get(season.season_number, [])
        counts = {state: sum(1 for e in eps if e["state"] == state) for state in ("have", "missing", "upcoming")}
        totals["episodes"] += len(eps)
        for state, value in counts.items():
            totals[state] += value
        out_seasons.append({
            "id": season.id,
            "seasonNumber": season.season_number,
            "name": season.season_name,
            "airDate": season.first_aired,
            "episodeCount": len(eps),
            "haveCount": counts["have"],
            "missingCount": counts["missing"],
            "upcomingCount": counts["upcoming"],
            "episodes": eps,
        })
    tmdb_id, imdb_id = series_ids(series)
    return {
        "seriesId": series.id,
        "title": series.title,
        "tmdbId": tmdb_id,
        "imdbId": imdb_id,
        "hasIds": bool(tmdb_id or imdb_id),
        "tmdbConfigured": tmdb_configured(),
        "syncedAt": series.episodes_synced_at.isoformat() if series.episodes_synced_at else None,
        "seasons": out_seasons,
        "totals": totals,
    }


# ---------------------------------------------------------------------------
# All series, in the background
# ---------------------------------------------------------------------------

class EpisodeSyncRunner:
    """Fetches every series one after another on one paced client. One run at a time."""

    def __init__(
        self,
        session_factory: Optional[Callable[[], Any]] = None,
        client_factory: Optional[Callable[[], Optional[TmdbClient]]] = None,
    ) -> None:
        self.session_factory = session_factory
        self.client_factory = client_factory
        self._task: Optional[asyncio.Task] = None
        self._status: Dict[str, Any] = self._blank("idle")

    @staticmethod
    def _blank(state: str) -> Dict[str, Any]:
        return {
            "state": state, "total": 0, "done": 0, "synced": 0, "skipped": 0, "failed": 0,
            "current": None, "failures": [], "skips": [], "startedAt": None, "finishedAt": None, "error": None,
        }

    @property
    def running(self) -> bool:
        return self._status["state"] == "running"

    def status(self) -> Dict[str, Any]:
        out = dict(self._status)
        out["failures"] = list(out["failures"])
        out["skips"] = list(out["skips"])
        return out

    def _sessions(self) -> Callable[[], Any]:
        if self.session_factory is not None:
            return self.session_factory
        from db.database import AsyncSessionLocal
        return AsyncSessionLocal

    def _client(self) -> Optional[TmdbClient]:
        return (self.client_factory or open_client)()

    def start(self) -> bool:
        """Start a run in the background; False when one is running already."""
        if self.running:
            return False
        self._status = self._blank("running")
        self._status["startedAt"] = datetime.now(timezone.utc).isoformat()
        self._task = asyncio.create_task(self._run())
        return True

    async def wait(self) -> None:
        if self._task is not None:
            await self._task

    async def _run(self) -> None:
        status = self._status
        client = None
        try:
            client = self._client()
            if client is None:
                raise TmdbError("No TMDB key is set on the server.")
            sessions = self._sessions()
            async with sessions() as db:
                rows = (await db.execute(select(Series.id, Series.title).order_by(Series.title))).all()
            status["total"] = len(rows)
            for series_id, title in rows:
                status["current"] = title
                try:
                    async with sessions() as db:
                        result = await sync_series(db, series_id, client)
                except SyncBusy:
                    status["skips"].append({"seriesId": series_id, "title": title, "reason": "busy",
                                            "message": "It was being fetched already."})
                    status["skipped"] += 1
                except Exception as exc:  # one series failing does not stop the run
                    logger.warning("Episode sync of a series failed", series_id=series_id, error=str(exc))
                    status["failures"].append({"seriesId": series_id, "title": title, "error": str(exc) or type(exc).__name__})
                    status["failed"] += 1
                else:
                    if result["status"] == "skipped":
                        status["skips"].append({"seriesId": series_id, "title": title,
                                                "reason": result["reason"], "message": result["message"]})
                        status["skipped"] += 1
                    else:
                        status["synced"] += 1
                        for season in result["failedSeasons"]:
                            status["failures"].append({
                                "seriesId": series_id, "title": title,
                                "error": f"Season {season['seasonNumber']}: {season['error']}",
                            })
                status["done"] += 1
            status["state"] = "done"
        except Exception as exc:
            logger.warning("Episode sync run failed", error=str(exc))
            status["state"] = "failed"
            status["error"] = str(exc) or type(exc).__name__
        finally:
            status["current"] = None
            status["finishedAt"] = datetime.now(timezone.utc).isoformat()
            if client is not None:
                await client.aclose()


runner = EpisodeSyncRunner()
