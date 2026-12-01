"""
The OMDb / TMDB lookups the web app makes through the backend (api/metadata_search.py),
so no metadata key is ever in the browser.

No network: OMDb's requests.get is replaced, TMDB's client gets an httpx.MockTransport.
"""

import logging
from unittest.mock import MagicMock

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from api import metadata_search
from services.episode_sync import TmdbClient

OMDB_KEY = "omdb-test-key-123"
TMDB_KEY = "tmdb-test-key-456"


@pytest.fixture()
def app():
    from api.mobile_auth import require_any_auth
    from main import app as fastapi_app

    async def _signed_in():
        return MagicMock()

    fastapi_app.dependency_overrides[require_any_auth] = _signed_in
    yield fastapi_app
    fastapi_app.dependency_overrides.clear()


@pytest.fixture()
def anonymous_app():
    from main import app as fastapi_app

    fastapi_app.dependency_overrides.clear()
    yield fastapi_app
    fastapi_app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def _no_pacing(monkeypatch):
    monkeypatch.setattr(metadata_search, "TMDB_MIN_INTERVAL", 0)
    monkeypatch.setattr(metadata_search, "_tmdb_next_slot", 0.0)


def _omdb_response(body, status=200):
    resp = MagicMock()
    resp.status_code = status
    resp.json.return_value = body
    return resp


async def _get(app, path, **params):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return await client.get(path, params=params)


# ---------------------------------------------------------------------------
# OMDb
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_omdb_query_needs_sign_in(anonymous_app):
    resp = await _get(anonymous_app, "/api/metadata-search/omdb/query", s="Heat")
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_omdb_query_passes_omdbs_reply_and_maps_the_params(app, monkeypatch):
    seen = {}

    def fake_get(url, params=None, timeout=None):
        seen.update(url=url, params=params)
        return _omdb_response({"Response": "True", "Title": "Heat", "Season": "1"})

    monkeypatch.setattr(metadata_search.settings, "omdb_api_key", OMDB_KEY)
    monkeypatch.setattr(metadata_search.requests, "get", fake_get)
    resp = await _get(app, "/api/metadata-search/omdb/query", i="tt0113277", season=1, episode=2, plot="full")
    assert resp.status_code == 200
    assert resp.json()["Title"] == "Heat"
    assert seen["params"] == {"apikey": OMDB_KEY, "i": "tt0113277", "plot": "full", "Season": 1, "Episode": 2}
    assert OMDB_KEY not in resp.text


@pytest.mark.asyncio
async def test_omdb_query_keeps_omdbs_not_found_reply(app, monkeypatch):
    monkeypatch.setattr(metadata_search.settings, "omdb_api_key", OMDB_KEY)
    monkeypatch.setattr(
        metadata_search.requests, "get",
        lambda *a, **k: _omdb_response({"Response": "False", "Error": "Movie not found!"}),
    )
    resp = await _get(app, "/api/metadata-search/omdb/query", t="Nothing Like This", type="movie")
    assert resp.status_code == 200
    assert resp.json() == {"Response": "False", "Error": "Movie not found!"}


@pytest.mark.asyncio
@pytest.mark.parametrize("params", [{}, {"s": "a", "t": "b"}, {"i": "tt1&apikey=x"}, {"s": "a", "type": "game"}])
async def test_omdb_query_rejects_bad_params(app, monkeypatch, params):
    monkeypatch.setattr(metadata_search.settings, "omdb_api_key", OMDB_KEY)
    resp = await _get(app, "/api/metadata-search/omdb/query", **params)
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_omdb_query_without_a_key_says_so(app, monkeypatch):
    monkeypatch.setattr(metadata_search.settings, "omdb_api_key", "")
    resp = await _get(app, "/api/metadata-search/omdb/query", s="Heat")
    assert resp.status_code == 503
    assert resp.json()["detail"] == "OMDb API key is not configured on the server."


@pytest.mark.asyncio
async def test_omdb_failures_never_show_the_url_or_key(app, monkeypatch, caplog):
    def boom(url, params=None, timeout=None):
        raise metadata_search.requests.ConnectionError(f"Max retries exceeded with url: /?apikey={OMDB_KEY}&s=Heat")

    monkeypatch.setattr(metadata_search.settings, "omdb_api_key", OMDB_KEY)
    monkeypatch.setattr(metadata_search.requests, "get", boom)
    with caplog.at_level(logging.DEBUG):
        for path, params in (
            ("/api/metadata-search/omdb/query", {"s": "Heat"}),
            ("/api/metadata-search/omdb/search", {"query": "Heat"}),
            ("/api/metadata-search/omdb/details", {"imdbId": "tt0113277"}),
        ):
            resp = await _get(app, path, **params)
            assert resp.status_code == 502
            assert resp.json()["detail"] == metadata_search.OMDB_FAILED
            assert OMDB_KEY not in resp.text
    assert OMDB_KEY not in caplog.text


@pytest.mark.asyncio
async def test_omdb_refused_key_is_the_apps_own_words(app, monkeypatch):
    monkeypatch.setattr(metadata_search.settings, "omdb_api_key", OMDB_KEY)
    monkeypatch.setattr(
        metadata_search.requests, "get",
        lambda *a, **k: _omdb_response({"Response": "False", "Error": "Invalid API key!"}, status=401),
    )
    resp = await _get(app, "/api/metadata-search/omdb/query", s="Heat")
    assert resp.status_code == 502
    assert resp.json()["detail"] == "OMDb refused the server's API key."


# ---------------------------------------------------------------------------
# TMDB
# ---------------------------------------------------------------------------


def _use_tmdb(monkeypatch, handler):
    """Route the proxy's TMDB client through ``handler`` and record each request."""
    requests_seen = []

    def _handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(request)
        return handler(request)

    monkeypatch.setattr(
        metadata_search, "open_tmdb_client",
        lambda: TmdbClient(TMDB_KEY, min_interval=0, max_retries=0, transport=httpx.MockTransport(_handler)),
    )
    return requests_seen


@pytest.mark.asyncio
async def test_tmdb_routes_need_sign_in(anonymous_app):
    for path in (
        "/api/metadata-search/tmdb/search/movie?query=Heat",
        "/api/metadata-search/tmdb/search/tv?query=Heat",
        "/api/metadata-search/tmdb/movie/949",
        "/api/metadata-search/tmdb/tv/1399",
        "/api/metadata-search/tmdb/tv/1399/external_ids",
        "/api/metadata-search/tmdb/tv/1399/season/1",
        "/api/metadata-search/tmdb/tv/1399/season/1/episode/1",
        "/api/metadata-search/tmdb/find/tt0944947",
    ):
        async with AsyncClient(transport=ASGITransport(app=anonymous_app), base_url="http://test") as client:
            assert (await client.get(path)).status_code == 401, path


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path, upstream_path, upstream_params",
    [
        ("/api/metadata-search/tmdb/search/movie?query=Heat&year=1995", "/3/search/movie", {"query": "Heat", "year": "1995"}),
        ("/api/metadata-search/tmdb/search/tv?query=Lost", "/3/search/tv", {"query": "Lost"}),
        ("/api/metadata-search/tmdb/movie/949", "/3/movie/949", {}),
        ("/api/metadata-search/tmdb/tv/1399", "/3/tv/1399", {}),
        ("/api/metadata-search/tmdb/tv/1399/external_ids", "/3/tv/1399/external_ids", {}),
        ("/api/metadata-search/tmdb/tv/1399/season/2", "/3/tv/1399/season/2", {}),
        ("/api/metadata-search/tmdb/tv/1399/season/2/episode/3", "/3/tv/1399/season/2/episode/3", {}),
        ("/api/metadata-search/tmdb/find/tt0944947", "/3/find/tt0944947", {"external_source": "imdb_id"}),
    ],
)
async def test_tmdb_routes_forward_to_tmdb(app, monkeypatch, path, upstream_path, upstream_params):
    seen = _use_tmdb(monkeypatch, lambda request: httpx.Response(200, json={"id": 1, "results": []}))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(path)
    assert resp.status_code == 200
    assert resp.json() == {"id": 1, "results": []}
    assert len(seen) == 1
    assert seen[0].url.path == upstream_path
    sent = dict(seen[0].url.params)
    assert sent.pop("api_key") == TMDB_KEY
    assert sent == upstream_params
    assert TMDB_KEY not in resp.text


@pytest.mark.asyncio
async def test_tmdb_not_found_is_a_404(app, monkeypatch):
    _use_tmdb(monkeypatch, lambda request: httpx.Response(404, json={"status_code": 34}))
    resp = await _get(app, "/api/metadata-search/tmdb/movie/999999999")
    assert resp.status_code == 404
    assert resp.json()["detail"] == "TMDB has nothing with that ID."


@pytest.mark.asyncio
async def test_tmdb_errors_are_the_apps_own_words(app, monkeypatch, caplog):
    _use_tmdb(monkeypatch, lambda request: httpx.Response(401, json={"status_message": "Invalid API key"}))
    with caplog.at_level(logging.DEBUG):
        resp = await _get(app, "/api/metadata-search/tmdb/search/tv", query="Lost")
    assert resp.status_code == 502
    assert resp.json()["detail"].startswith("TMDB refused the API key (401)")
    assert TMDB_KEY not in resp.text
    assert TMDB_KEY not in caplog.text


@pytest.mark.asyncio
async def test_tmdb_unreachable_never_shows_the_url(app, monkeypatch, caplog):
    def _down(request):
        raise httpx.ConnectError(f"could not connect to {request.url}")

    _use_tmdb(monkeypatch, _down)
    with caplog.at_level(logging.DEBUG):
        resp = await _get(app, "/api/metadata-search/tmdb/tv/1399")
    assert resp.status_code == 502
    assert TMDB_KEY not in resp.text
    assert TMDB_KEY not in caplog.text


@pytest.mark.asyncio
async def test_tmdb_without_a_key_says_so(app, monkeypatch):
    monkeypatch.setattr(metadata_search.settings, "tmdb_api_key", "")
    resp = await _get(app, "/api/metadata-search/tmdb/search/movie", query="Heat")
    assert resp.status_code == 503
    assert resp.json()["detail"] == "TMDB API key is not configured on the server."


@pytest.mark.asyncio
@pytest.mark.parametrize("path", [
    "/api/metadata-search/tmdb/movie/abc",
    "/api/metadata-search/tmdb/movie/0",
    "/api/metadata-search/tmdb/find/not-an-id",
    "/api/metadata-search/tmdb/search/movie",
])
async def test_tmdb_rejects_bad_input(app, monkeypatch, path):
    seen = _use_tmdb(monkeypatch, lambda request: httpx.Response(200, json={}))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(path)
    assert resp.status_code == 422
    assert seen == []


@pytest.mark.asyncio
async def test_tmdb_calls_share_one_pacing_slot(monkeypatch):
    waits = []
    clock = [100.0]

    async def fake_sleep(seconds):
        waits.append(round(seconds, 3))

    monkeypatch.setattr(metadata_search, "TMDB_MIN_INTERVAL", 0.25)
    monkeypatch.setattr(metadata_search.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(metadata_search.asyncio, "sleep", fake_sleep)
    await metadata_search._tmdb_pace()
    await metadata_search._tmdb_pace()
    await metadata_search._tmdb_pace()
    clock[0] += 5
    await metadata_search._tmdb_pace()
    assert waits == [0.25, 0.5]
