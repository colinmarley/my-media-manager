"""Filling in missing TMDB ids (D12): matching rules, the background run, a
person's pick, the routes and the job row. TMDB is never called: the client
runs on an httpx MockTransport, the database is the in-memory FakeSession.
"""

import logging
from unittest.mock import MagicMock

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from db.models import GenericDataStore, Movie, Series
from services import tmdb_backfill
from services.episode_sync import TmdbClient
from services.tmdb_backfill import Title
from tests.fake_db import FakeSession

KEY = "placeholder-tmdb-key-123"


async def _no_sleep(_seconds):
    return None


def _client(routes, calls=None, status=200, on_request=None):
    """TmdbClient answering ``routes[path]`` (a dict, or a callable of the query params)."""
    def handler(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append((request.url.path, dict(request.url.params)))
        if on_request:
            on_request()
        if status != 200:
            return httpx.Response(status, json={"status_message": "Invalid API key"})
        answer = routes.get(request.url.path, {})
        if callable(answer):
            answer = answer(dict(request.url.params))
        return httpx.Response(200, json=answer)

    return TmdbClient(KEY, base_url="https://tmdb.invalid/3", transport=httpx.MockTransport(handler),
                      min_interval=0, sleep=_no_sleep)


def _movie(movie_id, title, year=None, imdb=None, tmdb=None, raw=None):
    return Movie(id=movie_id, title=title, release_date=str(year) if year else None, imdb_id=imdb,
                 tmdb_id=tmdb, raw_data={"title": title, **(raw or {})})


def _title(**fields):
    values = dict(kind="movie", id="m1", title="Heat", year=1995, imdb_id=None, record_tmdb=None)
    values.update(fields)
    return Title(**values)


# ---------------------------------------------------------------------------
# matching
# ---------------------------------------------------------------------------

def test_titles_compare_without_case_accents_or_punctuation():
    norm = tmdb_backfill.normalize_title
    assert norm("Amélie") == norm("amelie")
    assert norm("Mission: Impossible") == norm("Mission Impossible")
    assert norm("Fast & Furious") == norm("Fast and Furious")
    assert norm("Alien") != norm("Aliens")


def test_an_exact_match_needs_the_same_title_and_year():
    candidates = [
        {"tmdbId": "1", "title": "Heat", "originalTitle": None, "year": 1995},
        {"tmdbId": "2", "title": "Heat", "originalTitle": None, "year": 1986},
        {"tmdbId": "3", "title": "Heat Wave", "originalTitle": None, "year": 1995},
        {"tmdbId": "4", "title": "La Haine", "originalTitle": "Hate", "year": 1995},
    ]
    assert [c["tmdbId"] for c in tmdb_backfill.exact_matches(_title(), candidates)] == ["1"]
    assert [c["tmdbId"] for c in tmdb_backfill.exact_matches(_title(title="Hate"), candidates)] == ["4"]
    assert tmdb_backfill.exact_matches(_title(year=None), candidates) == []


@pytest.mark.asyncio
async def test_an_imdb_id_found_once_is_taken():
    calls = []
    async with _client({"/3/find/tt0113277": {"movie_results": [{"id": 949, "title": "Heat"}]}}, calls) as client:
        result = await tmdb_backfill.resolve(client, _title(imdb_id="tt0113277"))
    assert (result["outcome"], result["method"], result["tmdbId"]) == ("filled", "imdb", "949")
    assert calls == [("/3/find/tt0113277", {"api_key": KEY, "external_source": "imdb_id"})]


@pytest.mark.asyncio
async def test_a_series_looks_in_the_tv_results():
    routes = {"/3/find/tt0057731": {"movie_results": [{"id": 1}], "tv_results": [{"id": 1419, "name": "Columbo"}]}}
    async with _client(routes) as client:
        result = await tmdb_backfill.resolve(client, _title(kind="series", title="Columbo", imdb_id="tt0057731"))
    assert result["tmdbId"] == "1419"


@pytest.mark.asyncio
async def test_a_search_is_accepted_only_for_one_exact_title_and_year():
    routes = {"/3/search/movie": {"results": [
        {"id": 949, "title": "Heat", "release_date": "1995-12-15"},
        {"id": 50, "title": "Heat", "release_date": "1986-03-01"},
    ]}}
    calls = []
    async with _client(routes, calls) as client:
        result = await tmdb_backfill.resolve(client, _title())
    assert (result["outcome"], result["method"], result["tmdbId"]) == ("filled", "search", "949")
    assert calls[0][1]["query"] == "Heat" and calls[0][1]["year"] == "1995"


@pytest.mark.asyncio
async def test_two_equal_matches_or_no_year_are_left_for_a_person_with_candidates():
    twins = {"/3/search/movie": {"results": [
        {"id": 1, "title": "Solaris", "release_date": "2002-11-27"},
        {"id": 2, "title": "Solaris", "release_date": "2002-01-01"},
    ]}}
    async with _client(twins) as client:
        result = await tmdb_backfill.resolve(client, _title(title="Solaris", year=2002))
    assert result["outcome"] == "undecided" and len(result["candidates"]) == 2
    assert result["reason"] == tmdb_backfill.REASONS["several_matches"]

    async with _client(twins) as client:
        result = await tmdb_backfill.resolve(client, _title(title="Solaris", year=None))
    assert result["outcome"] == "undecided" and result["reason"] == tmdb_backfill.REASONS["no_year"]


@pytest.mark.asyncio
async def test_no_exact_match_searches_again_without_the_year_for_candidates():
    def search(params):
        if "year" in params:
            return {"results": []}
        return {"results": [{"id": 7, "title": "Heat", "release_date": "1996-01-01"}]}

    async with _client({"/3/search/movie": search}) as client:
        result = await tmdb_backfill.resolve(client, _title())
    assert result["outcome"] == "undecided"
    assert [c["tmdbId"] for c in result["candidates"]] == ["7"]

    async with _client({"/3/search/movie": {"results": []}}) as client:
        assert (await tmdb_backfill.resolve(client, _title()))["outcome"] == "not_found"


@pytest.mark.asyncio
async def test_an_id_the_record_names_is_copied_without_asking_tmdb():
    calls = []
    async with _client({}, calls) as client:
        result = await tmdb_backfill.resolve(client, _title(record_tmdb="949"))
    assert (result["outcome"], result["tmdbId"]) == ("copied", "949") and calls == []


# ---------------------------------------------------------------------------
# the run
# ---------------------------------------------------------------------------

def _library():
    return [
        _movie("m-imdb", "Heat", 1995, imdb="tt0113277"),
        _movie("m-search", "Ran", 1985),
        _movie("m-twins", "Solaris", 2002),
        _movie("m-has", "Alien", 1979, tmdb="348"),
        _movie("m-record", "Brazil", 1985, raw={"externalIds": {"tmdbId": 68}}),
        Series(id="s1", title="Columbo", imdb_id="tt0057731", raw_data={"title": "Columbo"}),
    ]


ROUTES = {
    "/3/find/tt0113277": {"movie_results": [{"id": 949, "title": "Heat"}]},
    "/3/find/tt0057731": {"tv_results": [{"id": 1419, "name": "Columbo"}]},
    "/3/search/movie": lambda p: {
        "Ran": {"results": [{"id": 11645, "title": "Ran", "release_date": "1985-06-01"}]},
        "Solaris": {"results": [{"id": 1, "title": "Solaris", "release_date": "2002-11-27"},
                                {"id": 2, "title": "Solaris", "release_date": "2002-02-02"}]},
    }.get(p.get("query"), {"results": []}),
}


@pytest.mark.asyncio
async def test_a_run_fills_in_what_is_certain_and_keeps_the_rest_for_a_person(caplog):
    session = FakeSession(_library())
    calls = []
    runner = tmdb_backfill.TmdbBackfillRunner(session_factory=session, client_factory=lambda: _client(ROUTES, calls))

    preview = await tmdb_backfill.preview(session)
    assert (preview["missing"], preview["fromRecord"], preview["byImdb"], preview["byTitle"]) == (5, 1, 2, 2)

    with caplog.at_level(logging.DEBUG):
        assert runner.start()
        assert not runner.start()  # one run at a time
        await runner.wait()
    status = runner.status()
    assert status["state"] == "done"
    assert (status["total"], status["filled"], status["copied"], status["undecided"]) == (5, 3, 1, 1)

    movies = {m.id: m for m in session.all_of(Movie)}
    assert movies["m-imdb"].tmdb_id == "949"
    assert movies["m-imdb"].raw_data["externalIds"]["tmdbId"] == 949
    assert movies["m-search"].tmdb_id == "11645"
    assert movies["m-record"].tmdb_id == "68"
    assert movies["m-twins"].tmdb_id is None
    assert movies["m-has"].tmdb_id == "348"  # had one: not looked at
    assert session.all_of(Series)[0].tmdb_id == "1419"
    assert not any(path.endswith("/348") for path, _ in calls)

    results = await tmdb_backfill.list_results(session)
    assert {d["id"] for d in results["saved"]} == {"m-imdb", "m-search", "m-record", "s1"}
    [twins] = results["forPerson"]
    assert twins["id"] == "m-twins" and [c["tmdbId"] for c in twins["candidates"]] == ["1", "2"]

    # The key is in every request, and nowhere else.
    assert all(params["api_key"] == KEY for _path, params in calls)
    assert KEY not in repr(status) and KEY not in repr(results)
    assert not [r for r in caplog.records if KEY in r.getMessage()]


@pytest.mark.asyncio
async def test_a_second_run_skips_titles_left_for_a_person_unless_asked():
    session = FakeSession(_library())
    runner = tmdb_backfill.TmdbBackfillRunner(session_factory=session, client_factory=lambda: _client(ROUTES))
    runner.start()
    await runner.wait()

    runner.start()
    await runner.wait()
    assert (runner.status()["total"], runner.status()["skippedEarlier"]) == (0, 1)
    assert (await tmdb_backfill.preview(session))["leftForPerson"] == 1

    runner.start(retry=True)
    await runner.wait()
    assert runner.status()["total"] == 1 and runner.status()["undecided"] == 1


@pytest.mark.asyncio
async def test_an_id_set_meanwhile_is_never_overwritten():
    session = FakeSession([_movie("m1", "Heat", 1995, imdb="tt0113277")])

    def someone_else_saves():
        session.all_of(Movie)[0].tmdb_id = "1"

    runner = tmdb_backfill.TmdbBackfillRunner(
        session_factory=session, client_factory=lambda: _client(ROUTES, on_request=someone_else_saves),
    )
    runner.start()
    await runner.wait()
    assert session.all_of(Movie)[0].tmdb_id == "1"
    assert runner.status()["alreadySet"] == 1
    [doc] = session.all_of(GenericDataStore)
    assert doc.data["outcome"] == "already_set"


@pytest.mark.asyncio
async def test_an_id_another_title_has_is_left_for_a_person():
    session = FakeSession([_movie("m1", "Heat", 1995, imdb="tt0113277"), _movie("m2", "Heat (copy)", tmdb="949")])
    runner = tmdb_backfill.TmdbBackfillRunner(session_factory=session, client_factory=lambda: _client(ROUTES))
    runner.start()
    await runner.wait()
    movie = next(m for m in session.all_of(Movie) if m.id == "m1")
    assert movie.tmdb_id is None
    [left] = (await tmdb_backfill.list_results(session))["forPerson"]
    assert left["reason"] == "Heat (copy) has this TMDB ID already."


@pytest.mark.asyncio
async def test_a_run_can_be_stopped_between_titles():
    session = FakeSession(_library())
    runner = tmdb_backfill.TmdbBackfillRunner(session_factory=session)
    runner.client_factory = lambda: _client(ROUTES, on_request=runner.stop)
    runner.start()
    await runner.wait()
    status = runner.status()
    # Brazil (copied from its record, no request), then Columbo: its request asks to stop.
    assert status["state"] == "stopped" and status["done"] == 2 and status["total"] == 5
    assert not runner.stop()  # nothing running any more


@pytest.mark.asyncio
async def test_a_refused_key_stops_the_run_and_the_error_does_not_carry_it():
    session = FakeSession(_library())
    runner = tmdb_backfill.TmdbBackfillRunner(session_factory=session, client_factory=lambda: _client({}, status=401))
    runner.start()
    await runner.wait()
    status = runner.status()
    assert status["state"] == "failed" and "refused the API key" in status["error"]
    assert KEY not in status["error"]
    # Only Brazil, whose record names its id (no request), was saved before the refusal.
    assert {m.id: m.tmdb_id for m in session.all_of(Movie)} == {
        "m-imdb": None, "m-search": None, "m-twins": None, "m-has": "348", "m-record": "68",
    }


@pytest.mark.asyncio
async def test_no_key_fails_plainly():
    runner = tmdb_backfill.TmdbBackfillRunner(session_factory=FakeSession([]), client_factory=lambda: None)
    runner.start()
    await runner.wait()
    assert runner.status()["error"] == tmdb_backfill.NO_KEY


# ---------------------------------------------------------------------------
# a person's pick
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_person_picks_a_candidate_or_types_an_id():
    session = FakeSession([_movie("m1", "Solaris", 2002), _movie("m2", "Alien", tmdb="348")])
    result = await tmdb_backfill.choose(session, "movie", "m1", " 2 ")
    assert result["outcome"] == "chosen" and result["tmdbId"] == "2"
    assert session.all_of(Movie)[0].tmdb_id == "2"

    for record_id, value, status in (("m2", "1", 409), ("m1", "abc", 422), ("nope", "5", 404)):
        with pytest.raises(tmdb_backfill.ChooseError) as caught:
            await tmdb_backfill.choose(session, "movie", record_id, value)
        assert caught.value.status == status
    assert session.all_of(Movie)[1].tmdb_id == "348"


# ---------------------------------------------------------------------------
# routes and the job row
# ---------------------------------------------------------------------------

@pytest.fixture()
def app():
    from main import app as fastapi_app
    return fastapi_app


@pytest.mark.asyncio
async def test_routes_need_sign_in_and_a_key(app, monkeypatch):
    from api.mobile_auth import require_any_auth
    from db.database import get_db
    from services import episode_sync

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        assert (await ac.get("/api/catalog/tmdb-ids/preview")).status_code == 401

    session = FakeSession([_movie("m1", "Solaris", 2002)])

    async def override_db():
        yield session

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[require_any_auth] = lambda: MagicMock()
    monkeypatch.setattr(episode_sync.settings, "tmdb_api_key", "")
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            no_key = await ac.post("/api/catalog/tmdb-ids/backfill", json={})
            preview = (await ac.get("/api/catalog/tmdb-ids/preview")).json()
            chosen = await ac.post("/api/catalog/tmdb-ids/results/movie/m1/choose", json={"tmdbId": "2"})
            bad = await ac.post("/api/catalog/tmdb-ids/results/movie/m1/choose", json={"tmdbId": "3"})
            results = (await ac.get("/api/catalog/tmdb-ids/results")).json()
            status = (await ac.get("/api/catalog/tmdb-ids/backfill/status")).json()
    finally:
        app.dependency_overrides.clear()

    assert no_key.status_code == 503 and "No TMDB key" in no_key.json()["detail"]
    assert preview["missing"] == 1 and preview["tmdbConfigured"] is False
    assert chosen.status_code == 200 and chosen.json()["tmdbId"] == "2"
    assert bad.status_code == 409
    assert [d["id"] for d in results["saved"]] == ["m1"]
    assert "state" in status


def test_the_job_row_summarises_the_run(monkeypatch):
    from api import system_status
    from services import episode_sync

    monkeypatch.setattr(episode_sync.settings, "tmdb_api_key", "set")
    row = system_status.tmdb_backfill_job({
        "state": "done", "total": 10, "done": 10, "filled": 6, "copied": 1, "undecided": 2, "notFound": 1,
        "failed": 0, "startedAt": "a", "finishedAt": "b", "error": None,
    })
    assert row["id"] == "tmdb_backfill" and row["result"] == "ok" and row["enabled"] is True
    assert row["summary"] == "10 of 10 titles: 7 filled in, 3 left for you, 0 failed"
    assert system_status.tmdb_backfill_job({"state": "stopped"})["result"] == "stopped"
