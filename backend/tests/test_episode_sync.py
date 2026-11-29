"""
Episode catalogue: seasons and episodes from TMDB (services/episode_sync.py)
and the routes in api/episodes.py.

TMDB is never called: every client here runs on an ``httpx.MockTransport``
serving a small fake show. The sync and route tests need Postgres (set
INGRESS_TRIAGE_TEST_DATABASE_URL to a throwaway ``postgres:16``); the client
and helper tests run anywhere.
"""

import asyncio
import copy
import os
from datetime import date

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from services import episode_sync
from services.episode_sync import TmdbClient, TmdbError, covered_episodes, episode_state

TEST_DB_URL = os.environ.get("INGRESS_TRIAGE_TEST_DATABASE_URL")
integration = pytest.mark.skipif(not TEST_DB_URL, reason="INGRESS_TRIAGE_TEST_DATABASE_URL not set")


# ---------------------------------------------------------------------------
# fake TMDB
# ---------------------------------------------------------------------------

def _ep(number, name, air_date):
    return {"id": 9000 + number, "episode_number": number, "name": name, "air_date": air_date,
            "overview": f"About {name}.", "runtime": 44, "still_path": f"/still{number}.jpg"}


def _show():
    """Show 100: specials, a season that has aired, a season still airing."""
    return {
        "id": 100,
        "name": "Test Show",
        "seasons": {
            0: {"name": "Specials", "air_date": "2002-12-01", "episodes": [_ep(1, "Holiday Special", "2002-12-01")]},
            1: {"name": "Season 1", "air_date": "2001-01-01", "episodes": [
                _ep(1, "Pilot", "2001-01-01"), _ep(2, "Second", "2001-01-08"), _ep(3, "Third", "2001-01-15")]},
            2: {"name": "Season 2", "air_date": "2002-01-01", "episodes": [
                _ep(1, "Return", "2002-01-01"), _ep(2, "Next Year", "2099-01-01"), _ep(3, "Untitled", None)]},
        },
    }


class FakeTmdb:
    def __init__(self):
        self.shows = {100: _show()}
        self.imdb = {"tt0000100": 100}
        self.fail_seasons = set()
        self.paths = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.url.params.get("api_key") == "test-key"
        path = request.url.path.removeprefix("/3")
        self.paths.append(path)
        parts = path.strip("/").split("/")
        if parts[0] == "find":
            show_id = self.imdb.get(parts[1])
            return httpx.Response(200, json={"tv_results": [{"id": show_id}] if show_id else [], "movie_results": []})
        if parts[0] == "tv":
            show = self.shows.get(int(parts[1]))
            if show is None:
                return httpx.Response(404, json={"status_code": 34})
            if len(parts) == 2:
                return httpx.Response(200, json={
                    "id": show["id"], "name": show["name"],
                    "seasons": [{"season_number": n, "name": s["name"], "air_date": s["air_date"],
                                 "episode_count": len(s["episodes"]), "poster_path": f"/s{n}.jpg"}
                                for n, s in show["seasons"].items()],
                })
            number = int(parts[3])
            if number in self.fail_seasons:
                return httpx.Response(503)
            season = show["seasons"].get(number)
            if season is None:
                return httpx.Response(404)
            return httpx.Response(200, json={"season_number": number, "episodes": season["episodes"]})
        return httpx.Response(404)

    def client(self, sleeps=None) -> TmdbClient:
        async def no_sleep(seconds):
            if sleeps is not None:
                sleeps.append(seconds)
        return TmdbClient("test-key", transport=httpx.MockTransport(self.handler), min_interval=0, sleep=no_sleep)


def _client(handler, sleeps, **kwargs) -> TmdbClient:
    async def record(seconds):
        sleeps.append(seconds)
    return TmdbClient("test-key", transport=httpx.MockTransport(handler), min_interval=0, sleep=record, **kwargs)


# ---------------------------------------------------------------------------
# helpers and client (no database)
# ---------------------------------------------------------------------------

def test_a_multi_episode_file_covers_its_range():
    assert covered_episodes(1, None) == (1,)
    assert covered_episodes(1, 3) == (1, 2, 3)
    assert covered_episodes(4, 4) == (4,)
    assert covered_episodes(5, 2) == (5,)  # a backwards range is the first episode only
    assert covered_episodes(1, 99) == (1,)  # too wide to be real


def test_an_episode_is_missing_only_once_it_has_aired():
    on = date(2026, 11, 29)
    assert episode_state(True, "2099-01-01", on) == "have"
    assert episode_state(False, "2026-11-28", on) == "missing"
    assert episode_state(False, "2026-11-29", on) == "upcoming"  # airs today
    assert episode_state(False, "2027-01-01", on) == "upcoming"
    assert episode_state(False, None, on) == "upcoming"
    assert episode_state(False, "soon", on) == "upcoming"


def test_only_well_formed_ids_are_sent_to_tmdb():
    from db.models import Series

    odd = Series(id="x", title="X", tmdb_id="../1", imdb_id="nm0000001", raw_data={"externalIds": {"imdbId": "tt0000100"}})
    assert episode_sync.series_ids(odd) == (None, "tt0000100")
    plain = Series(id="y", title="Y", tmdb_id=" 100 ", imdb_id=None, raw_data={})
    assert episode_sync.series_ids(plain) == ("100", None)


async def test_rate_limit_waits_for_retry_after_then_succeeds():
    answers = [httpx.Response(429, headers={"Retry-After": "2"}), httpx.Response(200, json={"id": 1})]
    sleeps = []
    async with _client(lambda request: answers.pop(0), sleeps) as client:
        assert await client.get("/tv/1") == {"id": 1}
        assert client.requests == 2
    assert sleeps == [2.0]


async def test_server_errors_and_timeouts_are_retried_with_backoff_then_give_up():
    sleeps = []
    async with _client(lambda request: httpx.Response(500), sleeps) as client:
        with pytest.raises(TmdbError, match="gave up after 4 tries"):
            await client.get("/tv/1")
        assert client.requests == 4
    assert sleeps == [1.0, 2.0, 4.0]

    def timeout(request):
        raise httpx.ReadTimeout("slow", request=request)
    sleeps = []
    async with _client(timeout, sleeps, max_retries=1) as client:
        with pytest.raises(TmdbError, match="did not answer"):
            await client.get("/tv/1")
    assert sleeps == [1.0]


async def test_a_bad_key_and_a_404_are_not_retried():
    sleeps = []
    async with _client(lambda request: httpx.Response(401), sleeps) as client:
        with pytest.raises(TmdbError, match="refused the API key") as error:
            await client.get("/tv/1")
        assert "test-key" not in str(error.value)
        assert client.requests == 1
    async with _client(lambda request: httpx.Response(404), sleeps) as client:
        assert await client.get("/tv/1") is None
        assert client.requests == 1
    assert sleeps == []


async def test_requests_are_spaced_apart():
    now = [0.0]
    sleeps = []

    async def sleep(seconds):
        sleeps.append(round(seconds, 3))
        now[0] += seconds

    client = TmdbClient("test-key", transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})),
                        min_interval=0.25, sleep=sleep, clock=lambda: now[0])
    async with client:
        await client.get("/a")
        now[0] += 0.1
        await client.get("/b")
        now[0] += 1.0
        await client.get("/c")
    assert sleeps == [0.15]


# ---------------------------------------------------------------------------
# sync, on Postgres
# ---------------------------------------------------------------------------

@pytest.fixture()
async def sessions():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from db.models import Base

    engine = create_async_engine(TEST_DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


async def _seed(sessions, *, series_id="s1", title="Test Show", tmdb_id="100", imdb_id=None, raw=None, files=()):
    from db.models import MediaFile, Series

    async with sessions() as db:
        db.add(Series(id=series_id, title=title, tmdb_id=tmdb_id, imdb_id=imdb_id, raw_data=raw or {}))
        await db.flush()
        for i, (season, episode, end, role, available) in enumerate(files):
            db.add(MediaFile(
                id=f"{series_id}-f{i}", file_path=f"/lib/{series_id}/{i}.mkv", file_name=f"{i}.mkv",
                series_id=series_id, season_number=season, episode_number=episode, episode_end_number=end,
                role=role, is_available=available, file_size=1000,
            ))
        await db.commit()


FILES = (
    (1, 1, None, "episode", True),
    (1, 2, 3, "episode", True),      # S01E02-E03
    (2, 1, None, "episode", False),  # gone from disk
    (0, 1, None, "episode", True),   # the special
    (1, 2, None, "extra", True),     # an extra is not the episode
    (5, 1, None, "episode", True),   # TMDB has no season 5
)


async def _sync(sessions, fake, series_id="s1"):
    async with sessions() as db, fake.client() as client:
        return await episode_sync.sync_series(db, series_id, client)


async def _rows(sessions, series_id="s1"):
    from sqlalchemy import select

    from db.models import Episode, Season

    async with sessions() as db:
        seasons = {s.season_number: s for s in (await db.execute(select(Season).where(Season.series_id == series_id))).scalars()}
        episodes = {(e.season_number, e.episode_number): e
                    for e in (await db.execute(select(Episode).where(Episode.series_id == series_id))).scalars()}
    return seasons, episodes


@integration
@pytest.mark.integration
async def test_first_sync_saves_seasons_specials_and_file_links(sessions):
    await _seed(sessions, files=FILES)
    result = await _sync(sessions, FakeTmdb())

    assert result["status"] == "synced"
    assert {k: result[k] for k in ("tmdbId", "seasons", "episodes", "added", "updated", "removed",
                                   "withFiles", "missing", "upcoming", "unmatchedFiles", "failedSeasons")} == {
        "tmdbId": "100", "seasons": 3, "episodes": 7, "added": 7, "updated": 0, "removed": 0,
        "withFiles": 4, "missing": 1, "upcoming": 2, "unmatchedFiles": 1, "failedSeasons": [],
    }
    seasons, episodes = await _rows(sessions)
    assert sorted(seasons) == [0, 1, 2]
    assert seasons[0].season_name == "Specials"
    assert episodes[(1, 1)].title == "Pilot" and episodes[(1, 1)].air_date == "2001-01-01"
    assert episodes[(1, 1)].runtime == 44 and episodes[(1, 1)].tmdb_id == "9001"
    # Stored copies: the multi-episode file counts for E02 and E03; the missing file and the extra do not.
    assert [(k, e.has_file, e.file_count) for k, e in sorted(episodes.items())] == [
        ((0, 1), True, 1), ((1, 1), True, 1), ((1, 2), True, 1), ((1, 3), True, 1),
        ((2, 1), False, 0), ((2, 2), False, 0), ((2, 3), False, 0),
    ]
    assert episodes[(1, 2)].file_id == "s1-f1"
    assert (seasons[1].total_episodes, seasons[1].episodes_with_files, seasons[1].total_files) == (3, 3, 2)
    assert (seasons[2].episodes_with_files, seasons[2].total_files, seasons[2].last_aired) == (0, 0, "2099-01-01")


@integration
@pytest.mark.integration
async def test_a_second_sync_changes_nothing(sessions):
    await _seed(sessions, files=FILES)
    fake = FakeTmdb()
    await _sync(sessions, fake)
    _, before = await _rows(sessions)

    again = await _sync(sessions, fake)
    assert (again["added"], again["updated"], again["removed"], again["episodes"]) == (0, 0, 0, 7)
    seasons, after = await _rows(sessions)
    assert len(seasons) == 3
    assert {k: e.id for k, e in after.items()} == {k: e.id for k, e in before.items()}


@integration
@pytest.mark.integration
async def test_a_later_sync_adds_new_episodes_and_updates_titles(sessions):
    await _seed(sessions, files=FILES)
    fake = FakeTmdb()
    await _sync(sessions, fake)

    season2 = fake.shows[100]["seasons"][2]["episodes"]
    season2[2] = _ep(3, "Finally Named", "2099-02-01")
    season2.append(_ep(4, "Brand New", "2099-03-01"))
    fake.shows[100]["seasons"][3] = {"name": "Season 3", "air_date": None, "episodes": [_ep(1, "Announced", None)]}

    result = await _sync(sessions, fake)
    assert (result["added"], result["updated"], result["removed"]) == (2, 1, 0)
    assert (result["seasons"], result["episodes"], result["upcoming"]) == (4, 9, 4)
    _, episodes = await _rows(sessions)
    assert episodes[(2, 3)].title == "Finally Named" and episodes[(2, 3)].air_date == "2099-02-01"
    assert episodes[(3, 1)].title == "Announced"


@integration
@pytest.mark.integration
async def test_a_resync_removes_only_dropped_episodes_without_a_file(sessions):
    await _seed(sessions, files=FILES)
    fake = FakeTmdb()
    await _sync(sessions, fake)

    show = fake.shows[100]["seasons"]
    show[1]["episodes"] = show[1]["episodes"][:2]  # E03 dropped, but the E02-E03 file covers it
    show[2]["episodes"] = show[2]["episodes"][:2]  # E03 dropped, no file
    del show[0]                                    # specials dropped, but E01 has a file
    show[2]["episodes"][0] = _ep(1, "Return", "2002-01-01")

    result = await _sync(sessions, fake)
    assert result["removed"] == 1
    seasons, episodes = await _rows(sessions)
    assert (2, 3) not in episodes
    assert (1, 3) in episodes and (0, 1) in episodes
    assert 0 in seasons

    # With its file gone too, the dropped special goes on the next sync, and its season with it.
    from sqlalchemy import update

    from db.models import MediaFile
    async with sessions() as db:
        await db.execute(update(MediaFile).where(MediaFile.id == "s1-f3").values(is_available=False))
        await db.commit()
    result = await _sync(sessions, fake)
    assert result["removed"] == 1
    seasons, episodes = await _rows(sessions)
    assert 0 not in seasons and (0, 1) not in episodes


@integration
@pytest.mark.integration
async def test_a_failing_season_keeps_its_rows_and_the_others_are_saved(sessions):
    await _seed(sessions, files=FILES)
    fake = FakeTmdb()
    await _sync(sessions, fake)

    fake.shows[100]["seasons"][2]["episodes"] = [_ep(1, "Renamed", "2002-01-01")]
    fake.shows[100]["seasons"][1]["episodes"][0] = _ep(1, "Pilot (Extended)", "2001-01-01")
    fake.fail_seasons = {2}
    sleeps = []
    async with sessions() as db, fake.client(sleeps) as client:
        result = await episode_sync.sync_series(db, "s1", client)

    assert result["status"] == "synced"
    assert [f["seasonNumber"] for f in result["failedSeasons"]] == [2]
    assert "503" in result["failedSeasons"][0]["error"]
    assert sleeps == [1.0, 2.0, 4.0]  # retried, then given up
    assert result["updated"] == 1
    _, episodes = await _rows(sessions)
    assert episodes[(1, 1)].title == "Pilot (Extended)"
    assert episodes[(2, 1)].title == "Return" and (2, 2) in episodes and (2, 3) in episodes


@integration
@pytest.mark.integration
async def test_a_failing_season_on_the_first_sync_still_saves_the_rest(sessions):
    await _seed(sessions, files=FILES)
    fake = FakeTmdb()
    fake.fail_seasons = {1}
    result = await _sync(sessions, fake)
    assert [f["seasonNumber"] for f in result["failedSeasons"]] == [1]
    seasons, episodes = await _rows(sessions)
    assert sorted(seasons) == [0, 1, 2]  # the season itself is known from the show
    assert sorted(episodes) == [(0, 1), (2, 1), (2, 2), (2, 3)]


@integration
@pytest.mark.integration
async def test_the_tmdb_id_is_found_from_the_imdb_id_and_stored(sessions):
    await _seed(sessions, tmdb_id=None, imdb_id="tt0000100", raw={"title": "Test Show", "externalIds": {"imdbId": "tt0000100"}})
    fake = FakeTmdb()
    result = await _sync(sessions, fake)
    assert result["status"] == "synced" and result["tmdbId"] == "100"
    assert fake.paths[:2] == ["/find/tt0000100", "/tv/100"]

    from db.models import Series
    async with sessions() as db:
        series = await db.get(Series, "s1")
    assert series.tmdb_id == "100"
    assert series.raw_data["externalIds"] == {"imdbId": "tt0000100", "tmdbId": "100"}
    assert series.episodes_synced_at is not None


@integration
@pytest.mark.integration
async def test_a_wrong_stored_tmdb_id_falls_back_to_the_imdb_id(sessions):
    await _seed(sessions, tmdb_id="555", imdb_id="tt0000100")
    result = await _sync(sessions, FakeTmdb())
    assert result["status"] == "synced" and result["tmdbId"] == "100"


@integration
@pytest.mark.integration
async def test_series_tmdb_does_not_know_are_skipped_with_a_reason(sessions):
    await _seed(sessions, series_id="none", tmdb_id=None)
    await _seed(sessions, series_id="gone", tmdb_id="555")
    await _seed(sessions, series_id="nomatch", tmdb_id=None, imdb_id="tt0009999")
    fake = FakeTmdb()

    none = await _sync(sessions, fake, "none")
    assert (none["status"], none["reason"]) == ("skipped", "no_ids")
    assert fake.paths == []  # nothing to ask TMDB
    assert (await _sync(sessions, fake, "gone"))["reason"] == "tmdb_not_found"
    assert (await _sync(sessions, fake, "nomatch"))["reason"] == "no_tmdb_match"
    for series_id in ("none", "gone", "nomatch"):
        seasons, episodes = await _rows(sessions, series_id)
        assert seasons == {} and episodes == {}


@integration
@pytest.mark.integration
async def test_recompute_follows_file_changes(sessions):
    from sqlalchemy import update

    from db.models import MediaFile

    await _seed(sessions, files=FILES)
    await _sync(sessions, FakeTmdb())
    async with sessions() as db:
        await db.execute(update(MediaFile).where(MediaFile.id == "s1-f1").values(is_available=False))
        await db.execute(update(MediaFile).where(MediaFile.id == "s1-f2").values(is_available=True))
        summary = await episode_sync.recompute_series_files(db, "s1")
        await db.commit()
    assert summary == {"episodes": 7, "withFiles": 3, "unmatchedFiles": 1}
    seasons, episodes = await _rows(sessions)
    assert (episodes[(1, 2)].has_file, episodes[(1, 3)].has_file, episodes[(2, 1)].has_file) == (False, False, True)
    assert (seasons[1].episodes_with_files, seasons[1].total_files) == (1, 1)
    assert (seasons[2].episodes_with_files, seasons[2].total_files) == (1, 1)


@integration
@pytest.mark.integration
async def test_a_series_being_synced_is_not_synced_twice(sessions):
    await _seed(sessions)
    episode_sync._in_progress.add("s1")
    try:
        with pytest.raises(episode_sync.SyncBusy):
            await _sync(sessions, FakeTmdb())
    finally:
        episode_sync._in_progress.discard("s1")


# ---------------------------------------------------------------------------
# routes, on Postgres
# ---------------------------------------------------------------------------

@pytest.fixture()
async def api(sessions, monkeypatch):
    from api.mobile_auth import require_any_auth
    from db.database import get_db
    from main import app

    async def override():
        async with sessions() as session:
            yield session

    fake = FakeTmdb()
    monkeypatch.setattr(episode_sync, "open_client", lambda: fake.client())
    monkeypatch.setattr(episode_sync, "tmdb_configured", lambda: True)
    monkeypatch.setattr(episode_sync, "runner", episode_sync.EpisodeSyncRunner(session_factory=sessions))
    app.dependency_overrides[get_db] = override
    app.dependency_overrides[require_any_auth] = lambda: None
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            ac.fake = fake
            yield ac
    finally:
        app.dependency_overrides.clear()


@integration
@pytest.mark.integration
async def test_read_sync_and_read_again(api, sessions):
    await _seed(sessions, imdb_id="tt0000100", files=FILES)

    before = (await api.get("/api/catalog/series/s1/episodes")).json()
    assert (before["seasons"], before["syncedAt"], before["hasIds"], before["tmdbConfigured"]) == ([], None, True, True)

    synced = await api.post("/api/catalog/series/s1/episodes/sync")
    assert synced.status_code == 200, synced.text
    assert (synced.json()["episodes"], synced.json()["withFiles"], synced.json()["missing"]) == (7, 4, 1)

    body = (await api.get("/api/catalog/series/tt0000100/episodes")).json()  # by IMDb id, as the title page is
    assert body["syncedAt"] is not None
    assert body["totals"] == {"episodes": 7, "have": 4, "missing": 1, "upcoming": 2}
    assert [(s["seasonNumber"], s["haveCount"], s["episodeCount"]) for s in body["seasons"]] == [(0, 1, 1), (1, 3, 3), (2, 0, 3)]
    season2 = body["seasons"][2]["episodes"]
    assert [(e["episodeNumber"], e["title"], e["state"]) for e in season2] == [
        (1, "Return", "missing"), (2, "Next Year", "upcoming"), (3, "Untitled", "upcoming")]
    e2 = body["seasons"][1]["episodes"][1]
    assert (e2["hasFile"], e2["fileIds"], e2["airDate"]) == (True, ["s1-f1"], "2001-01-08")


@integration
@pytest.mark.integration
async def test_sync_route_errors(api, sessions, monkeypatch):
    await _seed(sessions, series_id="none", tmdb_id=None)
    await _seed(sessions, series_id="s1")

    assert (await api.get("/api/catalog/series/nope/episodes")).status_code == 404
    assert (await api.post("/api/catalog/series/nope/episodes/sync")).status_code == 404
    skipped = (await api.post("/api/catalog/series/none/episodes/sync")).json()
    assert (skipped["status"], skipped["reason"]) == ("skipped", "no_ids")
    assert "Edit" in skipped["message"]

    api.fake.fail_seasons = set()
    monkeypatch.setattr(episode_sync, "open_client", lambda: _client(lambda r: httpx.Response(500), []))
    failed = await api.post("/api/catalog/series/s1/episodes/sync")
    assert failed.status_code == 502 and "TMDB" in failed.json()["detail"]

    monkeypatch.setattr(episode_sync, "open_client", lambda: None)
    assert (await api.post("/api/catalog/series/s1/episodes/sync")).status_code == 503


@integration
@pytest.mark.integration
async def test_sync_all_runs_in_the_background_one_run_at_a_time(api, sessions, monkeypatch):
    await _seed(sessions, series_id="a", files=FILES)
    await _seed(sessions, series_id="b", tmdb_id=None)
    await _seed(sessions, series_id="c", tmdb_id="555")

    gate = asyncio.Event()
    fake = api.fake

    async def slow(request):
        await gate.wait()
        return fake.handler(request)

    runner = episode_sync.EpisodeSyncRunner(
        session_factory=sessions,
        client_factory=lambda: TmdbClient("test-key", transport=httpx.MockTransport(slow), min_interval=0),
    )
    monkeypatch.setattr(episode_sync, "runner", runner)

    started = await api.post("/api/catalog/episodes/sync-all")
    assert started.status_code == 200 and started.json()["state"] == "running"
    again = await api.post("/api/catalog/episodes/sync-all")
    assert again.status_code == 409
    gate.set()
    await runner.wait()

    status = (await api.get("/api/catalog/episodes/sync-all/status")).json()
    assert {k: status[k] for k in ("state", "total", "done", "synced", "skipped", "failed")} == {
        "state": "done", "total": 3, "done": 3, "synced": 1, "skipped": 2, "failed": 0}
    assert {s["seriesId"]: s["reason"] for s in status["skips"]} == {"b": "no_ids", "c": "tmdb_not_found"}
    assert (await api.get("/api/catalog/series/a/episodes")).json()["totals"]["episodes"] == 7

    monkeypatch.setattr(episode_sync, "tmdb_configured", lambda: False)
    assert (await api.post("/api/catalog/episodes/sync-all")).status_code == 503


@integration
@pytest.mark.integration
async def test_sync_all_records_a_failing_series_and_carries_on(api, sessions, monkeypatch):
    await _seed(sessions, series_id="a", title="A Show")
    await _seed(sessions, series_id="b", title="B Show")
    fake = api.fake
    calls = {"n": 0}

    def flaky(request):
        calls["n"] += 1
        if request.url.path == "/3/tv/100" and calls["n"] == 1:
            return httpx.Response(401)  # not retried: the first series fails at once
        return fake.handler(request)

    async def no_sleep(_seconds):
        return None

    runner = episode_sync.EpisodeSyncRunner(
        session_factory=sessions,
        client_factory=lambda: TmdbClient("test-key", transport=httpx.MockTransport(flaky), min_interval=0, sleep=no_sleep),
    )
    monkeypatch.setattr(episode_sync, "runner", runner)
    assert (await api.post("/api/catalog/episodes/sync-all")).status_code == 200
    await runner.wait()
    status = runner.status()
    assert (status["state"], status["synced"], status["failed"]) == ("done", 1, 1)
    assert status["failures"][0]["seriesId"] == "a" and "refused" in status["failures"][0]["error"]
