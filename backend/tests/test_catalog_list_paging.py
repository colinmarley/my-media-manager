"""
Search, sort and paging on the catalog list routes (GET /api/catalog/movies,
/series, /discs, /tapes with ?q, ?sort, ?limit, ?offset).

The validation tests and the "no parameters, same query as before" tests need
no database. The rest run against a real Postgres given by TEST_DATABASE_URL
(see tests/pg_test_db.py) and are skipped without it.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from tests.pg_test_db import SKIP_REASON, TEST_DB_URL

LIST_ROUTES = ("/api/catalog/movies", "/api/catalog/series", "/api/catalog/discs", "/api/catalog/tapes")


@pytest.fixture()
def app():
    from main import app as fastapi_app
    return fastapi_app


def _client(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


# ---------------------------------------------------------------------------
# Validation (no database)
# ---------------------------------------------------------------------------

def _empty_db():
    session = AsyncMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    result.all.return_value = []
    result.scalar_one.return_value = 0
    session.execute = AsyncMock(return_value=result)
    return session


@pytest.mark.asyncio
@pytest.mark.parametrize("path", LIST_ROUTES)
@pytest.mark.parametrize("query", [
    "sort=name", "sort=TITLE", "sort=", "limit=0", "limit=201", "limit=-1", "limit=ten",
    "offset=-1", "offset=x",
])
async def test_bad_parameters_are_a_422(app, path, query):
    from db.database import get_db

    db = _empty_db()

    async def override():
        yield db

    app.dependency_overrides[get_db] = override
    try:
        async with _client(app) as ac:
            resp = await ac.get(f"{path}?{query}")
        assert resp.status_code == 422, resp.text
        db.execute.assert_not_awaited()
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
@pytest.mark.parametrize("path", LIST_ROUTES)
async def test_edge_values_are_accepted(app, path):
    from db.database import get_db

    db = _empty_db()

    async def override():
        yield db

    app.dependency_overrides[get_db] = override
    try:
        async with _client(app) as ac:
            for query in ("limit=1", "limit=200&offset=0", "sort=-added&q=x", "offset=5", "q="):
                resp = await ac.get(f"{path}?{query}")
                assert resp.status_code == 200, (query, resp.text)
                assert resp.json() == []
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
@pytest.mark.parametrize("path,model", [
    ("/api/catalog/movies", "Movie"), ("/api/catalog/series", "Series"),
    ("/api/catalog/discs", "Disc"), ("/api/catalog/tapes", "Tape"),
])
async def test_without_parameters_the_query_is_unchanged(app, path, model):
    """No parameters: the first query is the old ``SELECT ... ORDER BY title``
    and nothing else (no LIMIT, no tie-breaker), and there is no count header."""
    from sqlalchemy import select

    from db import models
    from db.database import get_db

    db = _empty_db()

    async def override():
        yield db

    app.dependency_overrides[get_db] = override
    try:
        async with _client(app) as ac:
            resp = await ac.get(path)
        assert resp.status_code == 200
        assert "x-total-count" not in resp.headers
        table = getattr(models, model)
        first = db.execute.await_args_list[0].args[0]
        assert str(first) == str(select(table).order_by(table.title))
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("text,pattern", [
    ("alien", "%alien%"),
    ("100%", "%100\\%%"),
    ("a_b", "%a\\_b%"),
    ("back\\slash", "%back\\\\slash%"),
])
def test_like_wildcards_are_escaped(text, pattern):
    from api.catalog import _contains_pattern

    assert _contains_pattern(text) == pattern


def test_cors_exposes_the_count_header():
    from starlette.middleware.cors import CORSMiddleware

    from main import app

    cors = next(m for m in app.user_middleware if m.cls is CORSMiddleware)
    assert "X-Total-Count" in cors.kwargs["expose_headers"]


# ---------------------------------------------------------------------------
# Integration (real Postgres)
# ---------------------------------------------------------------------------

integration = pytest.mark.skipif(not TEST_DB_URL, reason=SKIP_REASON)

BASE = datetime(2024, 1, 1, tzinfo=timezone.utc)
MOVIES = [  # (id, title, days after BASE it was added)
    ("m1", "The Thing", 5),
    ("m2", "Alien", 1),
    ("m3", "An American Werewolf in London", 3),
    ("m4", "A Bug's Life", 4),
    ("m5", "Aliens", 2),
    ("m6", "100% Wolf", 6),
    ("m7", "Thelma & Louise", 7),
    ("m8", "Under_score", 8),
]


@pytest_asyncio.fixture()
async def db_app(app):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from api.mobile_auth import require_any_auth
    from db.database import get_db
    from db.models import Base, Disc, DiscMediaLink, DiscSet, MediaFile, Movie, Series, Tape

    engine = create_async_engine(TEST_DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def override_db():
        async with sessions() as session:
            yield session

    async def signed_in():
        return MagicMock()

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[require_any_auth] = signed_in

    async with sessions() as s:
        s.add_all([
            Movie(id=mid, title=title, raw_data={"title": title}, created_at=BASE + timedelta(days=days))
            for mid, title, days in MOVIES
        ])
        s.add_all([
            Series(id="s1", title="The Office", raw_data={"title": "The Office"}, created_at=BASE),
            Series(id="s2", title="Seinfeld", raw_data={"title": "Seinfeld"}, created_at=BASE + timedelta(days=1)),
        ])
        s.add_all([
            DiscSet(id="r-box", title="Alien Anthology", barcode="0111", packaging="box_set"),
            DiscSet(id="r-loose", title="Heat", barcode="0222", packaging="loose"),
        ])
        await s.flush()
        s.add_all([
            Disc(id="d1", title="Alien Anthology - Disc 1", set_id="r-box", raw_data={"title": "Alien Anthology - Disc 1"},
                 created_at=BASE),
            Disc(id="d2", title="Alien Anthology - Disc 2", set_id="r-box", raw_data={"title": "Alien Anthology - Disc 2"},
                 created_at=BASE + timedelta(days=1)),
            Disc(id="d3", title="Heat", barcode="0222", set_id="r-loose", raw_data={"title": "Heat"},
                 created_at=BASE + timedelta(days=2)),
            Disc(id="d4", title="The Bonus Disc", rip_intent="skip", raw_data={"title": "The Bonus Disc"},
                 created_at=BASE + timedelta(days=3)),
        ])
        s.add_all([
            Tape(id="t1", title="Birthday", tape_label="VHSC_0001", raw_data={"title": "Birthday"}, created_at=BASE),
            Tape(id="t2", title="Holiday", tape_label="VHSC_0002", raw_data={"title": "Holiday"},
                 created_at=BASE + timedelta(days=1)),
        ])
        await s.flush()
        s.add_all([
            # d1 has its own file; d2 is covered by its release's file.
            MediaFile(id="f1", file_path="/lib/a1.mkv", file_name="a1.mkv", disc_id="d1", release_id="r-box"),
            MediaFile(id="f2", file_path="/lib/a2.mkv", file_name="a2.mkv", release_id="r-box"),
            MediaFile(id="f3", file_path="/lib/b1.mkv", file_name="b1.mkv", tape_id="t2"),
            MediaFile(id="f4", file_path="/lib/b2.mkv", file_name="b2.mkv", tape_id="t2"),
        ])
        s.add(DiscMediaLink(disc_id="d3", media_type="movie", media_id="m2"))
        await s.commit()

    try:
        yield app
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


def _ids(resp):
    return [item["id"] for item in resp.json()]


@integration
class TestSearch:
    @pytest.mark.asyncio
    async def test_q_is_a_case_insensitive_title_substring(self, db_app):
        async with _client(db_app) as ac:
            resp = await ac.get("/api/catalog/movies", params={"q": "ALIEN"})
        assert resp.status_code == 200
        assert sorted(_ids(resp)) == ["m2", "m5"]
        assert "x-total-count" not in resp.headers

    @pytest.mark.asyncio
    @pytest.mark.parametrize("q,expected", [("%", ["m6"]), ("_", ["m8"]), ("100%", ["m6"]), ("e_s", [])])
    async def test_like_wildcards_match_only_themselves(self, db_app, q, expected):
        async with _client(db_app) as ac:
            resp = await ac.get("/api/catalog/movies", params={"q": q})
        assert sorted(_ids(resp)) == expected

    @pytest.mark.asyncio
    async def test_blank_q_matches_everything(self, db_app):
        async with _client(db_app) as ac:
            resp = await ac.get("/api/catalog/movies", params={"q": "  "})
        assert len(resp.json()) == len(MOVIES)

    @pytest.mark.asyncio
    async def test_series_search(self, db_app):
        async with _client(db_app) as ac:
            resp = await ac.get("/api/catalog/series", params={"q": "office"})
        assert _ids(resp) == ["s1"]

    @pytest.mark.asyncio
    async def test_tape_label_matches(self, db_app):
        async with _client(db_app) as ac:
            by_label = await ac.get("/api/catalog/tapes", params={"q": "vhsc_0002"})
            by_title = await ac.get("/api/catalog/tapes", params={"q": "birth"})
            both = await ac.get("/api/catalog/tapes", params={"q": "VHSC"})
        assert _ids(by_label) == ["t2"]
        assert _ids(by_title) == ["t1"]
        assert sorted(_ids(both)) == ["t1", "t2"]

    @pytest.mark.asyncio
    async def test_disc_barcode_is_an_exact_match(self, db_app):
        async with _client(db_app) as ac:
            own = await ac.get("/api/catalog/discs", params={"q": "0222"})
            release = await ac.get("/api/catalog/discs", params={"q": "0111"})
            partial = await ac.get("/api/catalog/discs", params={"q": "022"})
        assert _ids(own) == ["d3"]
        # A multi-disc release keeps the barcode on the release.
        assert sorted(_ids(release)) == ["d1", "d2"]
        assert _ids(partial) == []


@integration
class TestSort:
    @pytest.mark.asyncio
    async def test_title_order_ignores_a_leading_article(self, db_app):
        async with _client(db_app) as ac:
            resp = await ac.get("/api/catalog/movies", params={"sort": "title"})
        titles = [m["title"] for m in resp.json()]
        assert titles == [
            "100% Wolf", "Alien", "Aliens", "An American Werewolf in London", "A Bug's Life",
            "Thelma & Louise", "The Thing", "Under_score",
        ]
        async with _client(db_app) as ac:
            reverse = await ac.get("/api/catalog/movies", params={"sort": "-title"})
        assert [m["title"] for m in reverse.json()] == list(reversed(titles))

    @pytest.mark.asyncio
    async def test_added_order(self, db_app):
        by_added = [mid for mid, _title, _days in sorted(MOVIES, key=lambda m: m[2])]
        async with _client(db_app) as ac:
            oldest = await ac.get("/api/catalog/movies", params={"sort": "added"})
            newest = await ac.get("/api/catalog/movies", params={"sort": "-added"})
        assert _ids(oldest) == by_added
        assert _ids(newest) == list(reversed(by_added))

    @pytest.mark.asyncio
    async def test_no_sort_keeps_the_route_order(self, db_app):
        async with _client(db_app) as ac:
            plain = await ac.get("/api/catalog/movies")
            searched = await ac.get("/api/catalog/movies", params={"q": ""})
        assert _ids(searched) == _ids(plain)
        assert "x-total-count" not in plain.headers


@integration
class TestPaging:
    @pytest.mark.asyncio
    async def test_pages_cover_the_list_once_with_the_total(self, db_app):
        seen = []
        async with _client(db_app) as ac:
            for offset in (0, 3, 6, 9):
                resp = await ac.get("/api/catalog/movies", params={"sort": "added", "limit": 3, "offset": offset})
                assert resp.status_code == 200
                assert resp.headers["x-total-count"] == str(len(MOVIES))
                seen.extend(_ids(resp))
        assert seen == [mid for mid, _t, _d in sorted(MOVIES, key=lambda m: m[2])]

    @pytest.mark.asyncio
    async def test_total_counts_matches_before_paging(self, db_app):
        async with _client(db_app) as ac:
            resp = await ac.get("/api/catalog/movies", params={"q": "alien", "limit": 1})
        assert len(resp.json()) == 1
        assert resp.headers["x-total-count"] == "2"

    @pytest.mark.asyncio
    async def test_offset_past_the_end_is_an_empty_page(self, db_app):
        async with _client(db_app) as ac:
            discs = await ac.get("/api/catalog/discs", params={"limit": 10, "offset": 50})
            tapes = await ac.get("/api/catalog/tapes", params={"limit": 10, "offset": 50})
        assert discs.json() == [] and discs.headers["x-total-count"] == "4"
        assert tapes.json() == [] and tapes.headers["x-total-count"] == "2"

    @pytest.mark.asyncio
    async def test_paged_discs_carry_the_same_extras_as_the_full_list(self, db_app):
        async with _client(db_app) as ac:
            full = {d["id"]: d for d in (await ac.get("/api/catalog/discs")).json()}
            paged = {}
            for offset in range(4):
                resp = await ac.get("/api/catalog/discs", params={"sort": "added", "limit": 1, "offset": offset})
                paged.update({d["id"]: d for d in resp.json()})
        assert paged == full
        assert {k: (v["linkedFileCount"], v["ripState"]) for k, v in full.items()} == {
            "d1": (1, "ripped"), "d2": (0, "covered"), "d3": (0, "unripped"), "d4": (0, "skipped"),
        }

    @pytest.mark.asyncio
    async def test_paged_tapes_carry_the_same_extras_as_the_full_list(self, db_app):
        async with _client(db_app) as ac:
            full = (await ac.get("/api/catalog/tapes")).json()
            paged = (await ac.get("/api/catalog/tapes", params={"limit": 200})).json()
        assert paged == full
        assert {t["id"]: t["linkedFileCount"] for t in full} == {"t1": 0, "t2": 2}

    @pytest.mark.asyncio
    async def test_a_page_runs_a_fixed_number_of_queries(self, db_app):
        """Paging must not turn the per-disc extras into a query per disc."""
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
                await ac.get("/api/catalog/discs", params={"limit": 1})
                one = len(statements)
                statements.clear()
                await ac.get("/api/catalog/discs", params={"limit": 4})
                four = len(statements)
        finally:
            db_app.dependency_overrides[get_db] = override
        assert one == four
