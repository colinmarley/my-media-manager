"""Editing a title from its page: services/title_edit.py and api/title_edit.py."""

from unittest.mock import MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

from api import title_edit as api
from db.models import Movie, Series
from services import title_edit
from tests.fake_db import FakeSession


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------

def test_validate_keeps_only_the_named_fields():
    edit = title_edit.validate("movie", {"title": "  Heat  ", "year": "1995"})
    assert (edit.title, edit.year) == ("Heat", 1995)
    assert edit.named == ["title", "year"] and not edit.has("imdbId")


@pytest.mark.parametrize("body, field", [
    ({"title": "   "}, "title"),
    ({"year": "95"}, "year"),
    ({"year": 1500}, "year"),
    ({"type": "podcast"}, "type"),
    ({"imdbId": "0111161"}, "imdbId"),
    ({"imdbId": "see tt0111161"}, "imdbId"),
    ({"tmdbId": "abc"}, "tmdbId"),
])
def test_validate_names_the_input_that_is_wrong(body, field):
    with pytest.raises(title_edit.EditError) as raised:
        title_edit.validate("movie", body)
    assert raised.value.field == field


def test_validate_reads_an_id_out_of_an_imdb_address_and_clears_blank_values():
    edit = title_edit.validate("movie", {"imdbId": "https://www.imdb.com/title/tt0113277/", "tmdbId": " ", "year": ""})
    assert edit.imdb_id == "tt0113277" and edit.tmdb_id is None and edit.year is None


def test_a_show_cannot_become_another_type():
    with pytest.raises(title_edit.EditError):
        title_edit.validate("series", {"type": "movie"})
    assert title_edit.validate("series", {"type": "series"}).named == []


def test_apply_reports_only_what_changed():
    record = {"title": "Heat", "releaseDate": "15 Dec 1995", "externalIds": {"imdbId": "tt0113277"}}
    edit = title_edit.validate("movie", {"title": "Heat", "year": 1995, "imdbId": "tt0113277", "type": "movie"})
    after, changed = title_edit.apply("movie", record, edit, year=1995, media_type="movie")
    assert changed == [] and after == record


def test_apply_movie_year_title_and_type():
    record = {"title": "Heet", "releaseDate": "1994", "folderPath": "/lib/Movies/Heet (1994)"}
    edit = title_edit.validate("movie", {"title": "Heat", "year": 1995, "type": "documentary"})
    after, changed = title_edit.apply("movie", record, edit, year=1994, media_type="movie")
    assert changed == ["title", "year", "type"]
    assert (after["title"], after["releaseDate"], after["year"], after["mediaSubType"]) == ("Heat", "1995", 1995, "documentary")
    assert record["title"] == "Heet"  # the original is not touched


def test_apply_show_year_keeps_the_rest_of_the_running_dates():
    record = {"title": "Lost", "runningDates": "2005–2010", "runningYears": ["2005", "2010"]}
    edit = title_edit.validate("series", {"year": 2004})
    after, changed = title_edit.apply("series", record, edit, year=2005, media_type="series")
    assert changed == ["year"]
    assert after["runningDates"] == "2004–2010" and after["runningYears"] == ["2004"] and after["year"] == 2004


def test_changing_an_id_drops_the_answer_stored_for_the_old_one():
    record = {
        "title": "Heat", "imdbId": "tt0000001", "imdbID": "tt0000001",
        "externalIds": {"imdbId": "tt0000001", "tmdbId": 5, "tvdbId": 9},
        "omdbData": {"imdbID": "tt0000001"}, "tmdbData": {"id": 5},
    }
    edit = title_edit.validate("movie", {"imdbId": "tt0113277", "tmdbId": "949"})
    after, changed = title_edit.apply("movie", record, edit, year=None, media_type="movie")
    assert changed == ["imdbId", "tmdbId"]
    assert "omdbData" not in after and "tmdbData" not in after
    assert after["externalIds"] == {"imdbId": "tt0113277", "tmdbId": 949, "tvdbId": 9}
    assert (after["imdbId"], after["imdbID"], after["tmdbId"]) == ("tt0113277", "tt0113277", "949")


def test_clearing_an_id_removes_every_copy():
    record = {"title": "Heat", "imdbId": "tt0113277", "externalIds": {"imdbId": "tt0113277"}, "omdbData": {"imdbID": "tt0113277"}}
    after, changed = title_edit.apply(
        "movie", record, title_edit.validate("movie", {"imdbId": ""}), year=None, media_type="movie",
    )
    assert changed == ["imdbId"] and title_edit.imdb_of(after) is None and "imdbId" not in after


def test_provider_data_fills_details_and_missing_ids_but_not_the_title():
    omdb = {"Title": "HEAT", "Year": "1995", "imdbID": "tt0113277", "Runtime": "170 min", "Genre": "Crime, Drama", "Plot": "A crew.", "Country": "N/A"}
    tmdb = {"id": 949, "title": "Heat", "overview": "Other words.", "genres": [{"name": "Action"}]}
    after = title_edit.merge_provider_data("movie", {"title": "Heat (my copy)"}, omdb, tmdb)
    assert after["title"] == "Heat (my copy)"
    assert (after["runtime"], after["genres"], after["plot"]) == ("170 min", ["Crime", "Drama"], "A crew.")
    assert "countryOfOrigin" not in after
    assert title_edit.imdb_of(after) == "tt0113277" and title_edit.tmdb_of(after) == "949"
    assert title_edit.merge_provider_data("movie", {"title": "X", "omdbData": {"a": 1}}, None, None) == {"title": "X", "omdbData": {"a": 1}}


def test_provider_summary():
    summary = title_edit.provider_summary("movie", {"Title": "Heat", "Year": "1995", "imdbID": "tt0113277", "Plot": "N/A"}, {"id": 949, "overview": "A crew."})
    assert summary == {
        "found": True, "title": "Heat", "year": 1995, "imdbId": "tt0113277", "tmdbId": "949",
        "overview": "A crew.", "sources": ["IMDb", "TMDB"],
    }
    assert title_edit.provider_summary("movie", None, None)["found"] is False


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@pytest.fixture()
def app():
    from main import app as fastapi_app
    return fastapi_app


def _client(app, session):
    from api.mobile_auth import require_any_auth
    from db.database import get_db

    async def override_db():
        yield session

    async def override_auth():
        return MagicMock()

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[require_any_auth] = override_auth
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.fixture(autouse=True)
def _clear(app):
    yield
    app.dependency_overrides.clear()


def _movie(id_, title, **fields):
    raw = fields.pop("raw", None) or {"title": title}
    return Movie(id=id_, title=title, raw_data=raw, jellyfin_info={}, **fields)


async def test_edit_values_of_a_movie(app):
    movie = _movie("m1", "Heet", imdb_id="tt0113277", release_date="1994",
                   raw={"title": "Heet", "releaseDate": "1994", "externalIds": {"imdbId": "tt0113277"}})
    async with _client(app, FakeSession([movie])) as client:
        response = await client.get("/api/catalog/media/movie/m1/edit")
    assert response.status_code == 200
    data = response.json()
    assert data["values"] == {"title": "Heet", "year": 1994, "type": "movie", "imdbId": "tt0113277", "tmdbId": None}
    assert data["types"] == ["movie", "documentary", "live_performance", "home_video"] and data["catalogType"] == "movie"


async def test_patch_saves_the_document_and_its_columns(app):
    movie = _movie("m1", "Heet", imdb_id="tt0000001", tmdb_id="5", release_date="1994", omdb_data={"imdbID": "tt0000001"},
                   raw={"title": "Heet", "releaseDate": "1994", "imdbId": "tt0000001", "omdbData": {"imdbID": "tt0000001", "Rated": "R"},
                        "imageFiles": [{"fileName": "poster.jpg"}], "folderPath": "/lib/Documentaries/Heet (1994)"})
    session = FakeSession([movie])
    async with _client(app, session) as client:
        response = await client.patch("/api/catalog/media/documentary/m1", json={
            "title": "Heat", "year": 1995, "imdbId": "tt0113277", "tmdbId": "949", "type": "movie",
        })
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["changed"] == ["title", "year", "type", "imdbId", "tmdbId"] and data["refreshed"] is None
    assert data["mediaType"] == "movie"  # the explicit type wins over the Documentaries folder
    assert (movie.title, movie.release_date, movie.imdb_id, movie.tmdb_id) == ("Heat", "1995", "tt0113277", "949")
    assert movie.omdb_data == {} and movie.content_rating is None
    assert movie.image_files == [{"fileName": "poster.jpg"}]
    assert movie.raw_data["mediaSubType"] == "movie" and "id" not in movie.raw_data


async def test_patch_with_nothing_new_writes_nothing(app):
    movie = _movie("m1", "Heat", release_date="1995", raw={"title": "Heat", "releaseDate": "1995"})
    session = FakeSession([movie])
    before = session.commits if hasattr(session, "commits") else None
    async with _client(app, session) as client:
        response = await client.patch("/api/catalog/media/movie/m1", json={"title": "Heat", "year": "1995"})
    assert response.status_code == 200 and response.json()["changed"] == []
    if before is not None:
        assert session.commits == before


async def test_patch_refuses_a_bad_value_and_a_taken_imdb_id(app):
    session = FakeSession([_movie("m1", "Heat"), _movie("m2", "Ronin", imdb_id="tt0122690")])
    async with _client(app, session) as client:
        bad = await client.patch("/api/catalog/media/movie/m1", json={"year": "19955"})
        taken = await client.patch("/api/catalog/media/movie/m1", json={"imdbId": "tt0122690"})
    assert bad.status_code == 422 and bad.json()["detail"]["field"] == "year"
    assert taken.status_code == 409
    assert taken.json()["detail"]["message"] == "Ronin already has the IMDb ID tt0122690."


async def test_patch_with_refresh_stores_the_provider_answers(app, monkeypatch):
    asked = {}

    async def fake_fetch(kind, **ids):
        asked.update(kind=kind, **ids)
        return (
            {"imdbID": "tt0411008", "Rated": "TV-14", "Director": "N/A", "Actors": "Matthew Fox, Evangeline Lilly", "Genre": "Adventure, Drama"},
            {"id": 4607, "number_of_seasons": 6, "networks": [{"name": "ABC"}]},
        )

    monkeypatch.setattr(api, "fetch_provider_data", fake_fetch)
    show = Series(id="s1", title="Lost", imdb_id="tt0411008", raw_data={"title": "Lost", "imdbId": "tt0411008", "seasons": []},
                  jellyfin_info={}, running_years=["2004"])
    async with _client(app, FakeSession([show])) as client:
        response = await client.patch("/api/catalog/media/series/s1", json={"refresh": True})
    assert response.status_code == 200, response.text
    assert response.json()["refreshed"] == {"imdb": True, "tmdb": True} and response.json()["changed"] == []
    assert asked == {"kind": "series", "imdb_id": "tt0411008", "tmdb_id": None, "title": "Lost", "year": 2004}
    assert (show.content_rating, show.network, show.total_seasons, show.tmdb_id) == ("TV-14", "ABC", 6, "4607")
    assert show.raw_data["topCast"] == [{"actorName": "Matthew Fox"}, {"actorName": "Evangeline Lilly"}]
    assert "directors" not in show.raw_data and show.genres == ["Adventure", "Drama"]


async def test_lookup_returns_what_the_providers_call_the_title(app, monkeypatch):
    async def fake_fetch(kind, **ids):
        return {"Title": "Heat", "Year": "1995", "imdbID": ids["imdb_id"]}, None

    monkeypatch.setattr(api, "fetch_provider_data", fake_fetch)
    monkeypatch.setattr(api.metadata_enrichment_service, "omdb_api_key", "k")
    async with _client(app, FakeSession([])) as client:
        found = await client.post("/api/catalog/metadata-lookup", json={"catalogType": "movie", "imdbId": "tt0113277"})
        empty = await client.post("/api/catalog/metadata-lookup", json={"catalogType": "movie"})
    assert found.status_code == 200 and found.json()["title"] == "Heat" and found.json()["sources"] == ["IMDb"]
    assert empty.status_code == 422


async def test_lookup_says_when_the_server_has_no_keys(app, monkeypatch):
    monkeypatch.setattr(api.metadata_enrichment_service, "omdb_api_key", "")
    monkeypatch.setattr(api.metadata_enrichment_service, "tmdb_api_key", "")
    async with _client(app, FakeSession([])) as client:
        response = await client.post("/api/catalog/metadata-lookup", json={"catalogType": "movie", "title": "Heat"})
    assert response.status_code == 503
