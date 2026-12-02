"""
``ownedCopies`` on catalog movies and series, and the ``?owned=`` list filter.

The structure tests need no database. The counting tests run against a real
Postgres given by TEST_DATABASE_URL (see tests/pg_test_db.py) and are skipped
without it.
"""

from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from tests.pg_test_db import SKIP_REASON, TEST_DB_URL


@pytest.fixture()
def app():
    from api.mobile_auth import require_any_auth
    from main import app as fastapi_app

    async def signed_in():
        return MagicMock()

    fastapi_app.dependency_overrides[require_any_auth] = signed_in
    yield fastapi_app
    fastapi_app.dependency_overrides.clear()


def _client(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


# ---------------------------------------------------------------------------
# Structure (no database)
# ---------------------------------------------------------------------------

def _mock_db(rows=(), counts=()):
    session = AsyncMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = list(rows)
    result.all.return_value = list(counts)
    result.scalar_one.return_value = len(rows)
    session.execute = AsyncMock(return_value=result)
    return session


def _use(app, db):
    from db.database import get_db

    async def override():
        yield db

    app.dependency_overrides[get_db] = override


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/api/catalog/movies", "/api/catalog/series"])
@pytest.mark.parametrize("query,expected_calls", [
    ("", 2),                                   # the list, then one grouped count
    ("owned=true", 2),
    ("owned=true&limit=10&q=a&sort=title", 3),  # the total, the page, one grouped count
])
async def test_a_list_runs_one_grouped_count_query(app, path, query, expected_calls):
    from db.models import Movie

    rows = [Movie(id=f"m{i}", title=f"T{i}", raw_data={}) for i in range(5)]
    db = _mock_db(rows, counts=[("m1", 2), ("m3", 1)])
    _use(app, db)
    async with _client(app) as ac:
        resp = await ac.get(f"{path}?{query}")
    assert resp.status_code == 200, resp.text
    assert db.execute.await_count == expected_calls  # not one query per title
    assert [item["ownedCopies"] for item in resp.json()] == [0, 2, 0, 1, 0]
    last = str(db.execute.await_args_list[-1].args[0])
    assert "GROUP BY" in last and "UNION" in last


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/api/catalog/movies", "/api/catalog/series"])
async def test_owned_filter_must_be_a_boolean(app, path):
    db = _mock_db()
    _use(app, db)
    async with _client(app) as ac:
        resp = await ac.get(f"{path}?owned=maybe")
    assert resp.status_code == 422
    db.execute.assert_not_awaited()


def test_owned_filter_is_part_of_the_list_where_clause():
    from api.catalog import _owned_filter
    from db.models import Movie

    assert _owned_filter(Movie, "movie", None) is None
    assert "IN (SELECT" in str(_owned_filter(Movie, "movie", True)).upper()
    assert "NOT IN (SELECT" in str(_owned_filter(Movie, "movie", False)).upper()


# ---------------------------------------------------------------------------
# Counting (real Postgres)
# ---------------------------------------------------------------------------

integration = pytest.mark.skipif(not TEST_DB_URL, reason=SKIP_REASON)

MOVIES = {  # id -> expected ownedCopies
    "m0": 0,  # nothing
    "m1": 1,  # one disc
    "m2": 2,  # a disc and a tape
    "m3": 2,  # two discs
    "m4": 2,  # a two-disc release (release_contents); d-r1 is also linked directly, counted once
    "m5": 1,  # legacy disc.raw_data.mediaId only
}
SERIES = {"s0": 0, "s1": 1}


@pytest_asyncio.fixture()
async def db_app(app):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from db.database import get_db
    from db.models import (Base, Disc, DiscMediaLink, DiscSet, Movie, ReleaseContent, Series, Tape,
                           TapeMediaLink)

    engine = create_async_engine(TEST_DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def override_db():
        async with sessions() as session:
            yield session

    app.dependency_overrides[get_db] = override_db

    async with sessions() as s:
        s.add_all([Movie(id=mid, title=f"Movie {mid}", raw_data={}) for mid in MOVIES])
        s.add_all([Series(id=sid, title=f"Show {sid}", raw_data={}) for sid in SERIES])
        s.add(DiscSet(id="r1", title="Box", packaging="box_set"))
        await s.flush()
        s.add_all([
            Disc(id="d-m1", title="m1 disc", raw_data={}),
            Disc(id="d-m2", title="m2 disc", raw_data={}),
            Disc(id="d-m3a", title="m3 disc a", raw_data={}),
            Disc(id="d-m3b", title="m3 disc b", raw_data={}),
            Disc(id="d-r1", title="box disc 1", set_id="r1", raw_data={}),
            Disc(id="d-r2", title="box disc 2", set_id="r1", raw_data={}),
            Disc(id="d-m5", title="legacy", raw_data={"mediaId": "m5", "mediaType": "movie"}),
            Disc(id="d-s1", title="show disc", raw_data={}),
            Tape(id="t-m2", title="m2 tape", raw_data={}),
        ])
        await s.flush()
        s.add_all([
            DiscMediaLink(disc_id="d-m1", media_type="movie", media_id="m1"),
            DiscMediaLink(disc_id="d-m2", media_type="movie", media_id="m2"),
            DiscMediaLink(disc_id="d-m3a", media_type="movie", media_id="m3"),
            DiscMediaLink(disc_id="d-m3b", media_type="movie", media_id="m3"),
            DiscMediaLink(disc_id="d-r1", media_type="movie", media_id="m4"),
            DiscMediaLink(disc_id="d-s1", media_type="series", media_id="s1"),
            # A movie-typed link to a series id must not count for the series.
            DiscMediaLink(disc_id="d-m1", media_type="movie", media_id="s0"),
            TapeMediaLink(tape_id="t-m2", media_type="movie", media_id="m2"),
            ReleaseContent(release_id="r1", media_type="movie", media_id="m4"),
        ])
        await s.commit()

    try:
        yield app
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


def _owned(resp):
    return {item["id"]: item["ownedCopies"] for item in resp.json()}


@integration
class TestCounts:
    @pytest.mark.asyncio
    async def test_full_lists(self, db_app):
        async with _client(db_app) as ac:
            movies = await ac.get("/api/catalog/movies")
            series = await ac.get("/api/catalog/series")
        assert _owned(movies) == MOVIES
        assert _owned(series) == SERIES

    @pytest.mark.asyncio
    async def test_pages_carry_the_same_counts(self, db_app):
        seen = {}
        async with _client(db_app) as ac:
            for offset in range(0, len(MOVIES), 2):
                resp = await ac.get("/api/catalog/movies", params={"sort": "title", "limit": 2, "offset": offset})
                seen.update(_owned(resp))
            searched = await ac.get("/api/catalog/movies", params={"q": "m3"})
        assert seen == MOVIES
        assert _owned(searched) == {"m3": 2}

    @pytest.mark.asyncio
    async def test_single_item_gets(self, db_app):
        async with _client(db_app) as ac:
            for mid, expected in MOVIES.items():
                assert (await ac.get(f"/api/catalog/movies/{mid}")).json()["ownedCopies"] == expected
            assert (await ac.get("/api/catalog/series/s1")).json()["ownedCopies"] == 1
            assert (await ac.get("/api/catalog/series/s0")).json()["ownedCopies"] == 0

    @pytest.mark.asyncio
    async def test_matches_the_detail_pages_discs_and_tapes(self, db_app):
        async with _client(db_app) as ac:
            for mid, expected in MOVIES.items():
                linked = (await ac.get(f"/api/catalog/media/movie/{mid}/discs")).json()
                assert len(linked["discs"]) + len(linked["tapes"]) == expected, mid


@integration
class TestOwnedFilter:
    @pytest.mark.asyncio
    async def test_owned_true_and_false(self, db_app):
        owned = sorted(k for k, v in MOVIES.items() if v > 0)
        async with _client(db_app) as ac:
            yes = await ac.get("/api/catalog/movies", params={"owned": "true"})
            no = await ac.get("/api/catalog/movies", params={"owned": "false"})
            shows = await ac.get("/api/catalog/series", params={"owned": "true"})
        assert sorted(_owned(yes)) == owned and all(v > 0 for v in _owned(yes).values())
        assert _owned(no) == {"m0": 0}
        assert _owned(shows) == {"s1": 1}

    @pytest.mark.asyncio
    async def test_total_counts_only_owned_titles(self, db_app):
        seen = []
        async with _client(db_app) as ac:
            for offset in (0, 2, 4):
                resp = await ac.get("/api/catalog/movies",
                                    params={"owned": "true", "sort": "title", "limit": 2, "offset": offset})
                assert resp.headers["x-total-count"] == "5"
                seen.extend(_owned(resp))
            narrowed = await ac.get("/api/catalog/movies", params={"owned": "true", "q": "m0", "limit": 10})
        assert sorted(seen) == ["m1", "m2", "m3", "m4", "m5"]
        assert narrowed.json() == [] and narrowed.headers["x-total-count"] == "0"

    @pytest.mark.asyncio
    async def test_query_count_does_not_grow_with_the_page(self, db_app):
        from sqlalchemy import event

        from db.database import get_db

        statements = []
        override = db_app.dependency_overrides[get_db]

        async def counting_db():
            async for session in override():
                sync_engine = session.bind.sync_engine
                listener = lambda *args: statements.append(args[2])  # noqa: E731
                event.listen(sync_engine, "before_cursor_execute", listener)
                try:
                    yield session
                finally:
                    event.remove(sync_engine, "before_cursor_execute", listener)

        db_app.dependency_overrides[get_db] = counting_db
        try:
            async with _client(db_app) as ac:
                statements.clear()
                await ac.get("/api/catalog/movies", params={"limit": 1})
                one = len(statements)
                statements.clear()
                await ac.get("/api/catalog/movies", params={"limit": 6})
                six = len(statements)
                statements.clear()
                await ac.get("/api/catalog/movies")
                full = len(statements)
        finally:
            db_app.dependency_overrides[get_db] = override
        assert one == six == 3  # total, page, one grouped count
        assert full == 2
