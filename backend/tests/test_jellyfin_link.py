"""
GET /api/server-info and GET /api/catalog/{movies|series}/{id}/jellyfin: the
phone's "Watch in Jellyfin" button. Jellyfin itself is mocked (httpx.MockTransport
or a patched lookup); no database is needed.
"""

from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from config.settings import settings
from db.models import Movie, Series
from services import jellyfin

SECRET = "jellyfin-secret-key-value"


@pytest.fixture()
def app():
    from api.mobile_auth import require_any_auth
    from main import app as fastapi_app

    async def signed_in():
        return MagicMock()

    fastapi_app.dependency_overrides[require_any_auth] = signed_in
    yield fastapi_app
    fastapi_app.dependency_overrides.clear()


@pytest.fixture()
def no_jellyfin(monkeypatch):
    for name in ("jellyfin_url", "jellyfin_public_url", "jellyfin_api_key"):
        monkeypatch.setattr(settings, name, "")


def _client(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def _use_row(app, row):
    from db.database import get_db

    session = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = row
    result.all.return_value = []
    session.execute = AsyncMock(return_value=result)

    async def override():
        yield session

    app.dependency_overrides[get_db] = override
    return session


def _movie(**fields):
    base = dict(id="m1", title="Alien", release_date="1979-05-25", imdb_id="tt0078748", tmdb_id="348", raw_data={})
    base.update(fields)
    return Movie(**base)


def _series(**fields):
    base = dict(id="s1", title="The Office", running_years=["2005", "2013"], imdb_id="tt0386676",
                tmdb_id="2316", tvdb_id="73244", raw_data={})
    base.update(fields)
    return Series(**base)


# ---------------------------------------------------------------------------
# /api/server-info
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_server_info_is_null_when_jellyfin_is_not_set(app, no_jellyfin):
    async with _client(app) as ac:
        resp = await ac.get("/api/server-info")
    assert resp.status_code == 200
    assert resp.json() == {"jellyfinUrl": None}


@pytest.mark.asyncio
async def test_server_info_prefers_the_public_url_and_leaks_no_secret(app, monkeypatch):
    monkeypatch.setattr(settings, "jellyfin_url", "http://jellyfin:8096")
    monkeypatch.setattr(settings, "jellyfin_public_url", "http://user:pw-secret@jellyfin.lan:8096/?api_key=x#y")
    monkeypatch.setattr(settings, "jellyfin_api_key", SECRET)
    async with _client(app) as ac:
        resp = await ac.get("/api/server-info")
    assert resp.json() == {"jellyfinUrl": "http://jellyfin.lan:8096"}
    assert SECRET not in resp.text and "pw-secret" not in resp.text and "api_key" not in resp.text


@pytest.mark.asyncio
async def test_server_info_falls_back_to_the_api_url(app, monkeypatch, no_jellyfin):
    monkeypatch.setattr(settings, "jellyfin_url", "https://media.example/jellyfin/")
    async with _client(app) as ac:
        resp = await ac.get("/api/server-info")
    assert resp.json() == {"jellyfinUrl": "https://media.example/jellyfin"}


@pytest.mark.asyncio
async def test_a_url_that_is_not_http_counts_as_unset(app, monkeypatch, no_jellyfin):
    monkeypatch.setattr(settings, "jellyfin_url", "jellyfin:8096")
    async with _client(app) as ac:
        resp = await ac.get("/api/server-info")
    assert resp.json() == {"jellyfinUrl": None}


@pytest.mark.asyncio
async def test_server_info_needs_a_sign_in():
    from main import app as fastapi_app

    fastapi_app.dependency_overrides.clear()
    _use_row(fastapi_app, None)
    try:
        async with _client(fastapi_app) as ac:
            resp = await ac.get("/api/server-info")
        assert resp.status_code == 401
    finally:
        fastapi_app.dependency_overrides.clear()


def test_settings_page_shows_the_key_as_set_only():
    from api.server_settings import _read_only_rows

    keys = {row["key"] for row in _read_only_rows()}
    assert {"jellyfin_url", "jellyfin_public_url"} <= keys
    assert "jellyfin_api_key" not in keys


# ---------------------------------------------------------------------------
# Lookup against a mocked Jellyfin
# ---------------------------------------------------------------------------

def _jellyfin(items, seen=None, status=200):
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return httpx.Response(status, json={"Items": items, "TotalRecordCount": len(items)})
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.fixture()
def configured(monkeypatch):
    monkeypatch.setattr(settings, "jellyfin_url", "http://jellyfin:8096")
    monkeypatch.setattr(settings, "jellyfin_public_url", "http://jellyfin.lan:8096")
    monkeypatch.setattr(settings, "jellyfin_api_key", SECRET)


@pytest.mark.asyncio
async def test_lookup_matches_by_provider_id_and_sends_the_key_in_a_header(configured):
    seen = []
    items = [
        {"Id": "wrong", "Name": "Alien", "ProductionYear": 2030, "ProviderIds": {"Imdb": "tt9999999"}},
        {"Id": "abc123", "Name": "Alien (Director's Cut)", "ProviderIds": {"Imdb": "TT0078748", "Tmdb": "348"}},
    ]
    async with _jellyfin(items, seen) as client:
        link = await jellyfin.link_for_title("movie", _movie(), client)
    assert link == {"itemId": "abc123", "url": "http://jellyfin.lan:8096/web/#/details?id=abc123"}
    request = seen[0]
    assert request.url.host == "jellyfin" and request.url.path == "/Items"  # the API address, not the public one
    assert request.url.params["IncludeItemTypes"] == "Movie"
    assert request.url.params["SearchTerm"] == "Alien"
    assert SECRET not in str(request.url)
    assert request.headers["Authorization"] == f'MediaBrowser Token="{SECRET}"'


@pytest.mark.asyncio
async def test_series_lookup_can_match_on_tvdb(configured):
    seen = []
    items = [{"Id": "srs1", "Name": "The Office (US)", "ProviderIds": {"Tvdb": "73244"}}]
    async with _jellyfin(items, seen) as client:
        link = await jellyfin.link_for_title("series", _series(imdb_id=None, tmdb_id=None), client)
    assert link["itemId"] == "srs1"
    assert seen[0].url.params["IncludeItemTypes"] == "Series"


@pytest.mark.asyncio
async def test_without_provider_ids_a_single_title_and_year_match_wins(configured):
    items = [
        {"Id": "a79", "Name": "Alien", "ProductionYear": 1979, "ProviderIds": {}},
        {"Id": "a3", "Name": "Alien 3", "ProductionYear": 1992, "ProviderIds": {}},
    ]
    async with _jellyfin(items) as client:
        link = await jellyfin.link_for_title("movie", _movie(imdb_id=None, tmdb_id=None), client)
    assert link["itemId"] == "a79"


@pytest.mark.asyncio
async def test_two_same_title_candidates_are_not_guessed(configured):
    items = [{"Id": "x", "Name": "Alien", "ProviderIds": {}}, {"Id": "y", "Name": "Alien", "ProviderIds": {}}]
    async with _jellyfin(items) as client:
        link = await jellyfin.link_for_title("movie", _movie(imdb_id=None, tmdb_id=None, release_date=None), client)
    assert link == {"itemId": None, "url": "http://jellyfin.lan:8096/web/#/search.html?query=Alien"}


@pytest.mark.asyncio
async def test_no_match_falls_back_to_search(configured):
    async with _jellyfin([]) as client:
        link = await jellyfin.link_for_title("movie", _movie(title="Heat & Dust"), client)
    assert link == {"itemId": None, "url": "http://jellyfin.lan:8096/web/#/search.html?query=Heat%20%26%20Dust"}


@pytest.mark.asyncio
async def test_a_jellyfin_error_falls_back_to_search(configured):
    async with _jellyfin([], status=500) as client:
        link = await jellyfin.link_for_title("movie", _movie(), client)
    assert link["itemId"] is None and "search.html" in link["url"]


@pytest.mark.asyncio
async def test_without_a_key_jellyfin_is_not_called(configured, monkeypatch):
    monkeypatch.setattr(settings, "jellyfin_api_key", "")
    seen = []
    async with _jellyfin([{"Id": "abc"}], seen) as client:
        link = await jellyfin.link_for_title("movie", _movie(), client)
    assert seen == []
    assert link == {"itemId": None, "url": "http://jellyfin.lan:8096/web/#/search.html?query=Alien"}


@pytest.mark.asyncio
async def test_without_jellyfin_both_are_null(no_jellyfin):
    assert await jellyfin.link_for_title("movie", _movie()) == {"itemId": None, "url": None}


# ---------------------------------------------------------------------------
# The routes
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize("path,kind,row", [
    ("/api/catalog/movies/m1/jellyfin", "movie", _movie()),
    ("/api/catalog/series/s1/jellyfin", "series", _series()),
])
async def test_route_answers_the_lookup(app, configured, monkeypatch, path, kind, row):
    calls = []

    async def fake_find(media_type, found_row, client=None):
        calls.append((media_type, found_row.id))
        return "item-9"

    monkeypatch.setattr(jellyfin, "find_item_id", fake_find)
    _use_row(app, row)
    async with _client(app) as ac:
        resp = await ac.get(path)
    assert resp.status_code == 200
    assert resp.json() == {"itemId": "item-9", "url": "http://jellyfin.lan:8096/web/#/details?id=item-9"}
    assert calls == [(kind, row.id)]
    assert SECRET not in resp.text


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/api/catalog/movies/nope/jellyfin", "/api/catalog/series/nope/jellyfin"])
async def test_route_is_404_for_an_unknown_title(app, configured, path):
    _use_row(app, None)
    async with _client(app) as ac:
        resp = await ac.get(path)
    assert resp.status_code == 404
