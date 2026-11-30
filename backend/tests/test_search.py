"""
Tests for backend/api/search.py (GET /api/search, the top bar's search box).

The route runs against the in-memory FakeSession (tests/fake_db.py), which
evaluates the ILIKE / OR / IN / ORDER BY / LIMIT the route uses, so no
Postgres is needed.
"""

from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient

from api import search as search_api
from api.mobile_auth import require_any_auth
from db.models import Disc, GenericDataStore, MediaFile, Movie, Series, Tape
from tests.fake_db import FakeSession


def _rows():
    return [
        Movie(id="m1", title="Alien", release_date="1979-05-25", imdb_id="tt0078748", raw_data={}),
        Movie(id="m2", title="Aliens", release_date="1986", raw_data={}),
        Movie(id="m3", title="The Alienist Special", raw_data={"mediaSubType": "documentary"}),
        Movie(id="m4", title="100% Pure", raw_data={}),
        Movie(id="m5", title="Heat", raw_data={}),
        Series(id="s1", title="Resident Alien", running_years=["2021", "2022", "2023"], raw_data={}),
        Disc(id="d1", title="Alien Anthology Disc 1", format="Blu-ray", storage_type="Box", storage_id="MED0001", raw_data={}),
        Disc(id="d2", title="Heat", barcode="012345678905", storage_type="Binder", storage_id="BIN0002", raw_data={}),
        Tape(id="t1", title="Birthday 1994", tape_label="VHSC_0001", tape_type="vhs_c", storage_type="Box", storage_id="MED0001", raw_data={}),
        MediaFile(id="f1", file_path="/library/Movies/Alien (1979)/Alien (1979).mkv", file_name="Alien (1979).mkv",
                  movie_id="m1", location="library", role="main", is_available=True),
        MediaFile(id="f2", file_path="/library/TV/Resident Alien/S01E01.mkv", file_name="Resident Alien S01E01.mkv",
                  series_id="s1", location="library", role="episode", season_number=1, episode_number=1, is_available=True),
        MediaFile(id="f3", file_path="/ingest/alien_extra_t03.mkv", file_name="alien_extra_t03.mkv",
                  location="ingest", disc_id="d1", is_available=False),
        GenericDataStore(id="Box:MED0001", collection="storage_locations", data={"name": "Sci-fi shelf"}),
        GenericDataStore(id="Binder:EMPTY01", collection="storage_locations", data={"name": "Alien binder"}),
        GenericDataStore(id="other", collection="something_else", data={"name": "Alien"}),
    ]


@pytest.fixture()
def client_app():
    from db.database import get_db
    from main import app

    session = FakeSession(_rows())

    async def _db():
        yield session

    async def _signed_in():
        return object()

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[require_any_auth] = _signed_in
    yield app
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(require_any_auth, None)


async def _get(app, **params):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        return await ac.get("/api/search", params=params)


def _group(body, kind):
    return next(group for group in body["groups"] if group["kind"] == kind)


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("query,expected", [
    ("alien", "%alien%"),
    ("100%", "%100\\%%"),
    ("a_b", "%a\\_b%"),
    ("back\\slash", "%back\\\\slash%"),
])
def test_like_pattern_escapes_wildcards(query, expected):
    assert search_api.like_pattern(query) == expected


def test_match_rank_orders_exact_prefix_contains():
    assert search_api.match_rank("Alien", "alien") == 0
    assert search_api.match_rank("Aliens", "alien") == 1
    assert search_api.match_rank("Resident Alien", "alien") == 2
    assert search_api.match_rank("Heat", "alien") == 3
    assert search_api.match_rank(None, "alien") == 3


# ---------------------------------------------------------------------------
# Route
# ---------------------------------------------------------------------------

def test_route_requires_sign_in():
    from main import app

    route = next(r for r in app.routes if isinstance(r, APIRoute) and r.path == "/api/search")
    assert any(dep.call is require_any_auth for dep in route.dependant.dependencies)


@pytest.mark.asyncio
async def test_anonymous_caller_gets_401():
    from db.database import get_db
    from main import app

    session = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    session.execute = AsyncMock(return_value=result)

    async def _db():
        yield session

    app.dependency_overrides[get_db] = _db
    try:
        resp = await _get(app, q="alien")
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert resp.status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["a", "  a  ", " "])
async def test_query_needs_two_characters(client_app, q):
    resp = await _get(client_app, q=q)
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "QUERY_TOO_SHORT"


@pytest.mark.asyncio
async def test_query_and_limit_are_bounded(client_app):
    assert (await _get(client_app)).status_code == 422
    assert (await _get(client_app, q="x" * 101)).status_code == 422
    assert (await _get(client_app, q="alien", limit=0)).status_code == 422
    assert (await _get(client_app, q="alien", limit=11)).status_code == 422


@pytest.mark.asyncio
async def test_groups_are_always_present_in_order(client_app):
    resp = await _get(client_app, q="zzzz")
    assert resp.status_code == 200
    body = resp.json()
    assert body["query"] == "zzzz"
    assert [g["kind"] for g in body["groups"]] == ["titles", "discs", "files", "locations"]
    assert [g["label"] for g in body["groups"]] == ["Titles", "Discs & Tapes", "Library files", "Shelves"]
    assert all(g["items"] == [] and g["more"] is False for g in body["groups"])


@pytest.mark.asyncio
async def test_titles_are_case_insensitive_and_ranked_exact_prefix_contains(client_app):
    body = (await _get(client_app, q="ALIEN")).json()
    titles = _group(body, "titles")["items"]
    assert [t["id"] for t in titles] == ["m1", "m2", "s1", "m3"]
    alien, aliens, resident, doc = titles
    assert alien == {"kind": "title", "id": "m1", "mediaType": "movie", "title": "Alien", "year": "1979"}
    assert aliens["year"] == "1986"
    assert resident["mediaType"] == "series" and resident["year"] == "2021–2023"
    assert doc["mediaType"] == "documentary" and doc["year"] is None


@pytest.mark.asyncio
async def test_imdb_id_finds_the_title(client_app):
    body = (await _get(client_app, q="tt0078748")).json()
    assert [t["id"] for t in _group(body, "titles")["items"]] == ["m1"]


@pytest.mark.asyncio
async def test_like_wildcards_in_the_query_match_literally(client_app):
    percent = (await _get(client_app, q="0%")).json()
    assert [t["id"] for t in _group(percent, "titles")["items"]] == ["m4"]
    underscore = (await _get(client_app, q="t_3")).json()
    # "t_3" must not match "t03"-style names through the single-character wildcard.
    assert _group(underscore, "files")["items"] == []
    literal = (await _get(client_app, q="extra_t03")).json()
    assert [f["id"] for f in _group(literal, "files")["items"]] == ["f3"]


@pytest.mark.asyncio
async def test_per_group_cap_and_more_flag(client_app):
    body = (await _get(client_app, q="alien", limit=2)).json()
    titles = _group(body, "titles")
    assert len(titles["items"]) == 2 and titles["more"] is True
    files = _group(body, "files")
    assert len(files["items"]) == 2 and files["more"] is True


@pytest.mark.asyncio
async def test_discs_and_tapes(client_app):
    body = (await _get(client_app, q="vhsc_0001")).json()
    assert _group(body, "discs")["items"] == [{
        "kind": "tape", "id": "t1", "title": "Birthday 1994", "tapeLabel": "VHSC_0001", "tapeType": "vhs_c",
        "storageType": "Box", "storageId": "MED0001",
    }]
    by_barcode = (await _get(client_app, q="012345678905")).json()
    assert [d["id"] for d in _group(by_barcode, "discs")["items"]] == ["d2"]
    by_title = (await _get(client_app, q="anthology")).json()
    assert _group(by_title, "discs")["items"][0] == {
        "kind": "disc", "id": "d1", "title": "Alien Anthology Disc 1", "format": "Blu-ray",
        "storageType": "Box", "storageId": "MED0001",
    }


@pytest.mark.asyncio
async def test_files_name_their_title(client_app):
    body = (await _get(client_app, q="alien")).json()
    files = {f["id"]: f for f in _group(body, "files")["items"]}
    assert files["f1"]["title"] == {"id": "m1", "mediaType": "movie", "title": "Alien"}
    assert files["f2"]["title"] == {"id": "s1", "mediaType": "series", "title": "Resident Alien"}
    assert files["f2"]["seasonNumber"] == 1 and files["f2"]["episodeNumber"] == 1
    assert files["f3"]["title"] is None
    assert files["f3"]["discId"] == "d1" and files["f3"]["location"] == "ingest"
    assert files["f3"]["missing"] is True and files["f1"]["missing"] is False


@pytest.mark.asyncio
async def test_locations_by_id_and_by_name(client_app):
    by_id = (await _get(client_app, q="med0001")).json()
    assert _group(by_id, "locations")["items"] == [
        {"kind": "location", "storageType": "Box", "storageId": "MED0001", "name": "Sci-fi shelf"},
    ]
    by_name = (await _get(client_app, q="sci-fi")).json()
    assert [l["storageId"] for l in _group(by_name, "locations")["items"]] == ["MED0001"]
    # A named but empty binder, and only the storage_locations collection.
    alien = (await _get(client_app, q="alien")).json()
    assert _group(alien, "locations")["items"] == [
        {"kind": "location", "storageType": "Binder", "storageId": "EMPTY01", "name": "Alien binder"},
    ]
    unnamed = (await _get(client_app, q="bin0002")).json()
    assert _group(unnamed, "locations")["items"] == [
        {"kind": "location", "storageType": "Binder", "storageId": "BIN0002", "name": None},
    ]


@pytest.mark.asyncio
async def test_whitespace_in_the_query_is_collapsed(client_app):
    body = (await _get(client_app, q="  resident   alien ")).json()
    assert body["query"] == "resident alien"
    assert [t["id"] for t in _group(body, "titles")["items"]] == ["s1"]
