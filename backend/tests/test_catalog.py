"""
Tests for backend/api/catalog.py

Covers movies, series, and discs CRUD endpoints.
Uses dependency injection mocking so no real database is required.
"""

import pytest
from unittest.mock import AsyncMock, MagicMock

from httpx import AsyncClient, ASGITransport


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_movie(id: str = "movie1", title: str = "Test Movie", imdb_id: str = "tt1234567"):
    row = MagicMock()
    row.id = id
    row.imdb_id = imdb_id
    row.raw_data = {"title": title, "imdbId": imdb_id}
    return row


def _make_series(id: str = "series1", title: str = "Test Series", imdb_id: str = "tt7777777"):
    row = MagicMock()
    row.id = id
    row.imdb_id = imdb_id
    row.raw_data = {"title": title, "imdbId": imdb_id}
    return row


def _make_disc(id: str = "disc1", title: str = "Test Disc", format: str = "Blu-ray"):
    row = MagicMock()
    row.id = id
    row.format = format
    row.raw_data = {"title": title, "format": format}
    # Every disc has a release. _make_db(single=row) answers every lookup with
    # this same row, so it also stands in for its own loose release.
    row.set_id = "loose-release-1"
    row.packaging = "loose"
    return row


def _make_tape(id: str = "tape1", title: str = "Test Tape", tape_type: str = "vhs"):
    row = MagicMock()
    row.id = id
    row.tape_type = tape_type
    row.raw_data = {"title": title, "tapeType": tape_type}
    return row


def _make_media_file(
    id: str = "file1",
    file_name: str = "Test File.mkv",
    disc_id: str | None = None,
    tape_id: str | None = None,
):
    row = MagicMock()
    row.id = id
    row.file_name = file_name
    row.file_path = f"/ark/media/jellyfin/{file_name}"
    row.file_size = 123456789
    row.detected_media_type = "movie"
    row.assignment_status = "unassigned"
    row.target_path = None
    row.organization_status = None
    row.created_at = None
    row.disc_id = disc_id
    row.tape_id = tape_id
    row.release_id = None
    row.source_kind = None
    # Inventory columns (all unset for a file that was never scanned).
    for name in INVENTORY_FIELDS:
        setattr(row, name, None)
    return row


INVENTORY_FIELDS = (
    "relative_path", "role", "season_number", "episode_number", "episode_end_number", "location",
    "container", "video_codec", "resolution_category", "width", "height", "hdr_format",
    "audio_codec", "audio_channels", "duration_ms", "bitrate", "probed_at", "probe_error",
    "is_available", "missing_since", "movie_id", "series_id",
)


def _make_sequential_db(*results):
    """Mock AsyncSession where each execute() call returns the next result in
    order — needed for endpoints that run more than one distinct query
    (e.g. link_media_file: look up the file, then verify the target disc/tape
    exists)."""
    session = AsyncMock()
    mock_results = []
    for r in results:
        mock_result = MagicMock()
        if isinstance(r, list):
            mock_result.scalars.return_value.all.return_value = r
        else:
            mock_result.scalar_one_or_none.return_value = r
        mock_results.append(mock_result)
    session.execute = AsyncMock(side_effect=mock_results)
    session.add = MagicMock()
    session.commit = AsyncMock()
    session.refresh = AsyncMock()
    return session


def _make_db(*, single=None, rows=None):
    """Build a mock AsyncSession supporting both list and single-row queries."""
    session = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = single
    result.scalars.return_value.all.return_value = rows if rows is not None else []
    session.execute = AsyncMock(return_value=result)
    session.add = MagicMock()
    session.commit = AsyncMock()
    session.refresh = AsyncMock()
    return session


@pytest.fixture()
def app():
    from main import app as fastapi_app
    return fastapi_app


@pytest.fixture()
def signed_in(app):
    """A signed-in caller: the catalog routers need one on every route, reads
    included. Tests that check the 401 leave this out."""
    from api.mobile_auth import require_any_auth

    async def _signed_in():
        return MagicMock()

    app.dependency_overrides[require_any_auth] = _signed_in
    yield
    app.dependency_overrides.pop(require_any_auth, None)


# ===========================================================================
# Movies
# ===========================================================================

class TestMovies:
    @pytest.mark.asyncio
    async def test_list_movies_empty(self, app, signed_in):
        from db.database import get_db

        db = _make_db(rows=[])

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/movies")
            assert resp.status_code == 200
            assert resp.json() == []
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_list_movies_returns_data(self, app, signed_in):
        from db.database import get_db

        movie = _make_movie()
        db = _make_db(rows=[movie])

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/movies")
            assert resp.status_code == 200
            data = resp.json()
            assert len(data) == 1
            assert data[0]["id"] == "movie1"
            assert data[0]["title"] == "Test Movie"
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_get_movie_found(self, app, signed_in):
        from db.database import get_db

        movie = _make_movie()
        db = _make_db(single=movie)

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/movies/movie1")
            assert resp.status_code == 200
            assert resp.json()["id"] == "movie1"
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_get_movie_not_found(self, app, signed_in):
        from db.database import get_db

        db = _make_db(single=None)

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/movies/missing")
            assert resp.status_code == 404
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_lookup_movie_no_params_returns_400(self, app, signed_in):
        from db.database import get_db

        db = _make_db()

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/movies/lookup")
            assert resp.status_code == 400
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_lookup_movie_by_imdb_id_found(self, app, signed_in):
        from db.database import get_db

        movie = _make_movie()
        db = _make_db(single=movie)

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/movies/lookup?imdbId=tt1234567")
            assert resp.status_code == 200
            assert resp.json()["id"] == "movie1"
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_lookup_movie_not_found_returns_null(self, app, signed_in):
        from db.database import get_db

        db = _make_db(single=None)

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/movies/lookup?titleLower=nonexistent")
            assert resp.status_code == 200
            assert resp.json() is None
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_upsert_movie_requires_auth(self, app):
        from db.database import get_db

        db = _make_db(single=None)

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.put("/api/catalog/movies/movie1", json={"title": "Movie"})
            assert resp.status_code == 401
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_upsert_movie_creates_new(self, app):
        from db.database import get_db
        from api.mobile_auth import require_any_auth

        db = _make_db(single=None)

        async def override_db():
            yield db

        async def override_session():
            return MagicMock()

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[require_any_auth] = override_session
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.put(
                    "/api/catalog/movies/new-movie-id",
                    json={"title": "New Movie"},
                )
            assert resp.status_code == 200
            assert resp.json()["id"] == "new-movie-id"
            assert resp.json()["title"] == "New Movie"
            db.add.assert_called_once()
            db.commit.assert_awaited_once()
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_upsert_movie_updates_existing(self, app):
        from db.database import get_db
        from api.mobile_auth import require_any_auth

        existing = _make_movie(id="movie1")
        db = _make_db(single=existing)

        async def override_db():
            yield db

        async def override_session():
            return MagicMock()

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[require_any_auth] = override_session
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.put(
                    "/api/catalog/movies/movie1",
                    json={"title": "Updated Movie"},
                )
            assert resp.status_code == 200
            db.add.assert_not_called()
            db.commit.assert_awaited_once()
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_delete_movie(self, app):
        from db.database import get_db
        from api.mobile_auth import require_any_auth

        db = _make_db()

        async def override_db():
            yield db

        async def override_session():
            return MagicMock()

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[require_any_auth] = override_session
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.delete("/api/catalog/movies/movie1")
            assert resp.status_code == 200
            assert resp.json()["deleted"] == "movie1"
            db.commit.assert_awaited_once()
        finally:
            app.dependency_overrides.clear()


# ===========================================================================
# Series
# ===========================================================================

class TestSeries:
    @pytest.mark.asyncio
    async def test_list_series_empty(self, app, signed_in):
        from db.database import get_db

        db = _make_db(rows=[])

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/series")
            assert resp.status_code == 200
            assert resp.json() == []
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_list_series_returns_data(self, app, signed_in):
        from db.database import get_db

        series = _make_series()
        db = _make_db(rows=[series])

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/series")
            assert resp.status_code == 200
            data = resp.json()
            assert len(data) == 1
            assert data[0]["id"] == "series1"
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_get_series_found(self, app, signed_in):
        from db.database import get_db

        series = _make_series()
        db = _make_db(single=series)

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/series/series1")
            assert resp.status_code == 200
            assert resp.json()["id"] == "series1"
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_get_series_not_found(self, app, signed_in):
        from db.database import get_db

        db = _make_db(single=None)

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/series/missing")
            assert resp.status_code == 404
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_lookup_series_no_params_returns_400(self, app, signed_in):
        from db.database import get_db

        db = _make_db()

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/series/lookup")
            assert resp.status_code == 400
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_lookup_series_by_imdb_id_found(self, app, signed_in):
        from db.database import get_db

        series = _make_series()
        db = _make_db(single=series)

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/series/lookup?imdbId=tt7777777")
            assert resp.status_code == 200
            assert resp.json()["id"] == "series1"
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_upsert_series_requires_auth(self, app):
        from db.database import get_db

        db = _make_db(single=None)

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.put("/api/catalog/series/s1", json={"title": "Series"})
            assert resp.status_code == 401
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_upsert_series_creates_new(self, app):
        from db.database import get_db
        from api.mobile_auth import require_any_auth

        db = _make_db(single=None)

        async def override_db():
            yield db

        async def override_session():
            return MagicMock()

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[require_any_auth] = override_session
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.put(
                    "/api/catalog/series/new-series-id",
                    json={"title": "New Series"},
                )
            assert resp.status_code == 200
            assert resp.json()["id"] == "new-series-id"
            assert resp.json()["title"] == "New Series"
            db.add.assert_called_once()
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_delete_series(self, app):
        from db.database import get_db
        from api.mobile_auth import require_any_auth

        db = _make_db()

        async def override_db():
            yield db

        async def override_session():
            return MagicMock()

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[require_any_auth] = override_session
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.delete("/api/catalog/series/series1")
            assert resp.status_code == 200
            assert resp.json()["deleted"] == "series1"
            db.commit.assert_awaited_once()
        finally:
            app.dependency_overrides.clear()


# ===========================================================================
# Discs
# ===========================================================================

class TestDiscs:
    @pytest.mark.asyncio
    async def test_list_discs_empty(self, app, signed_in):
        from db.database import get_db

        db = _make_db(rows=[])

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/discs")
            assert resp.status_code == 200
            assert resp.json() == []
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_list_discs_returns_data(self, app, signed_in):
        from db.database import get_db

        disc = _make_disc()
        db = _make_db(rows=[disc])

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/discs")
            assert resp.status_code == 200
            data = resp.json()
            assert len(data) == 1
            assert data[0]["id"] == "disc1"
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_list_discs_includes_linked_file_count(self, app, signed_in):
        """Regression coverage for the "Has files" filter bug: the web app's
        library filter fell back to guessing 1 file per linked disc because
        discs.video_files is never actually populated by the rip-linking flow.
        list_discs now returns a real linkedFileCount computed from
        media_files.disc_id, which that filter was updated to prefer."""
        from db.database import get_db

        ripped_disc = _make_disc(id="disc1")
        unripped_disc = _make_disc(id="disc2")

        discs_result = MagicMock()
        discs_result.scalars.return_value.all.return_value = [ripped_disc, unripped_disc]

        counts_result = MagicMock()
        counts_result.all.return_value = [("disc1", 3)]

        # ripState reads the files tied to a disc or release, and the disc title links.
        files_result = MagicMock()
        files_result.all.return_value = []
        links_result = MagicMock()
        links_result.scalars.return_value.all.return_value = []

        db = AsyncMock()
        loans_result = MagicMock()
        loans_result.scalars.return_value.all.return_value = []

        db.execute = AsyncMock(side_effect=[discs_result, counts_result, files_result, links_result, loans_result])

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/discs")
            assert resp.status_code == 200
            by_id = {d["id"]: d for d in resp.json()}
            assert by_id["disc1"]["linkedFileCount"] == 3
            assert by_id["disc2"]["linkedFileCount"] == 0
            assert by_id["disc2"]["ripState"] == "unripped"
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_get_disc_found(self, app):
        from db.database import get_db

        disc = _make_disc()
        db = _make_db(single=disc)

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/discs/disc1")
            assert resp.status_code == 200
            assert resp.json()["id"] == "disc1"
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_get_disc_not_found(self, app):
        from db.database import get_db

        db = _make_db(single=None)

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/discs/missing")
            assert resp.status_code == 404
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_upsert_disc_requires_auth(self, app):
        from db.database import get_db

        db = _make_db(single=None)

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.put("/api/catalog/discs/disc1", json={"title": "Disc"})
            assert resp.status_code == 401
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_upsert_disc_creates_new(self, app):
        from db.database import get_db
        from api.mobile_auth import require_any_auth

        db = _make_db(single=None)

        async def override_db():
            yield db

        async def override_session():
            return MagicMock()

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[require_any_auth] = override_session
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.put(
                    "/api/catalog/discs/new-disc-id",
                    json={"title": "New Disc", "format": "4K UHD"},
                )
            assert resp.status_code == 200
            assert resp.json()["id"] == "new-disc-id"
            assert resp.json()["title"] == "New Disc"
            # The disc, plus the loose release made for a disc saved without a set.
            added = [call.args[0] for call in db.add.call_args_list]
            assert [type(row).__name__ for row in added] == ["DiscSet", "Disc"]
            assert added[0].packaging == "loose"
            assert added[1].set_id == added[0].id
            # The loose release is in releaseId only; to clients the disc is not in a set.
            assert resp.json()["releaseId"] == added[0].id
            assert "setId" not in resp.json()
            db.commit.assert_awaited_once()
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_upsert_disc_updates_existing_and_syncs_columns(self, app):
        """Regression test: upsert_disc previously only synced title/format to
        columns on edit, leaving barcode/condition/etc stale in the column
        (even though raw_data — and therefore GET responses — reflected the
        edit). search_discs() filters on the barcode COLUMN directly, so a
        stale column made an edited disc silently unfindable by its new
        barcode."""
        from db.database import get_db
        from api.mobile_auth import require_any_auth

        existing = _make_disc(id="disc1")
        db = _make_db(single=existing)

        async def override_db():
            yield db

        async def override_session():
            return MagicMock()

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[require_any_auth] = override_session
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.put(
                    "/api/catalog/discs/disc1",
                    json={"title": "Updated Disc", "barcode": "012345678905", "condition": "good"},
                )
            assert resp.status_code == 200
            db.add.assert_not_called()
            db.commit.assert_awaited_once()
            assert existing.barcode == "012345678905"
            assert existing.condition == "good"
            assert existing.title == "Updated Disc"
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_upsert_disc_syncs_storage_location_columns(self, app):
        from db.database import get_db
        from api.mobile_auth import require_any_auth

        existing = _make_disc(id="disc1")
        db = _make_db(single=existing)

        async def override_db():
            yield db

        async def override_session():
            return MagicMock()

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[require_any_auth] = override_session
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.put(
                    "/api/catalog/discs/disc1",
                    json={"title": "Updated Disc", "storageType": "Binder", "storageId": "MED0001"},
                )
            assert resp.status_code == 200
            assert existing.storage_type == "Binder"
            assert existing.storage_id == "MED0001"
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_search_discs_no_params_returns_empty(self, app):
        from db.database import get_db

        db = _make_db()

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/discs/search")
            assert resp.status_code == 200
            assert resp.json() == []
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_search_discs_by_title(self, app):
        from db.database import get_db

        disc = _make_disc()
        db = _make_db(rows=[disc])

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/discs/search?title=Test")
            assert resp.status_code == 200
            data = resp.json()
            assert len(data) == 1
            assert data[0]["id"] == "disc1"
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_search_discs_by_barcode(self, app):
        from db.database import get_db

        disc = _make_disc()
        db = _make_db(rows=[disc])

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/discs/search?barcode=012345678905")
            assert resp.status_code == 200
            assert len(resp.json()) == 1
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_delete_disc(self, app):
        from db.database import get_db
        from api.mobile_auth import require_any_auth

        db = _make_db()

        async def override_db():
            yield db

        async def override_session():
            return MagicMock()

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[require_any_auth] = override_session
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.delete("/api/catalog/discs/disc1")
            assert resp.status_code == 200
            assert resp.json()["deleted"] == "disc1"
            db.commit.assert_awaited_once()
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_list_disc_files(self, app, signed_in):
        from db.database import get_db

        f = _make_media_file(disc_id="disc1")
        db = _make_db(rows=[f])

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/discs/disc1/files")
            assert resp.status_code == 200
            data = resp.json()
            assert len(data) == 1
            assert data[0]["id"] == "file1"
            assert data[0]["fileName"] == "Test File.mkv"
        finally:
            app.dependency_overrides.clear()


# ===========================================================================
# Tapes
# ===========================================================================

class TestTapes:
    @pytest.mark.asyncio
    async def test_list_tapes_empty(self, app, signed_in):
        from db.database import get_db

        db = _make_db(rows=[])

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/tapes")
            assert resp.status_code == 200
            assert resp.json() == []
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_list_tapes_includes_linked_file_count(self, app, signed_in):
        """Mirrors test_list_discs_includes_linked_file_count: list_tapes
        returns a real linkedFileCount computed from media_files.tape_id,
        the honest "has this been digitized" signal for tapes."""
        from db.database import get_db

        digitized_tape = _make_tape(id="tape1")
        undigitized_tape = _make_tape(id="tape2")

        tapes_result = MagicMock()
        tapes_result.scalars.return_value.all.return_value = [digitized_tape, undigitized_tape]

        counts_result = MagicMock()
        counts_result.all.return_value = [("tape1", 2)]

        db = AsyncMock()
        loans_result = MagicMock()
        loans_result.scalars.return_value.all.return_value = []

        db.execute = AsyncMock(side_effect=[tapes_result, counts_result, loans_result])

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/tapes")
            assert resp.status_code == 200
            by_id = {t["id"]: t for t in resp.json()}
            assert by_id["tape1"]["linkedFileCount"] == 2
            assert by_id["tape2"]["linkedFileCount"] == 0
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_create_tape(self, app, signed_in):
        from db.database import get_db

        db = _make_db(single=None)

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.post(
                    "/api/catalog/tapes",
                    json={"title": "Home Movie 1994", "tapeType": "vhs", "tapeLabel": "VHS_0001"},
                )
            assert resp.status_code == 200
            data = resp.json()
            assert data["title"] == "Home Movie 1994"
            db.add.assert_called_once()
            db.commit.assert_awaited_once()
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_get_tape_found(self, app, signed_in):
        from db.database import get_db

        tape = _make_tape()
        db = _make_db(single=tape)

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/tapes/tape1")
            assert resp.status_code == 200
            assert resp.json()["id"] == "tape1"
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_get_tape_not_found(self, app, signed_in):
        from db.database import get_db

        db = _make_db(single=None)

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/tapes/missing")
            assert resp.status_code == 404
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_upsert_tape_requires_auth(self, app):
        from db.database import get_db

        db = _make_db(single=None)

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.put("/api/catalog/tapes/tape1", json={"title": "Tape"})
            assert resp.status_code == 401
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_upsert_tape_updates_existing_and_syncs_columns(self, app):
        from db.database import get_db
        from api.mobile_auth import require_any_auth

        existing = _make_tape(id="tape1")
        db = _make_db(single=existing)

        async def override_db():
            yield db

        async def override_session():
            return MagicMock()

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[require_any_auth] = override_session
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.put(
                    "/api/catalog/tapes/tape1",
                    json={"title": "Updated Tape", "brand": "TDK", "condition": "fair"},
                )
            assert resp.status_code == 200
            db.add.assert_not_called()
            assert existing.brand == "TDK"
            assert existing.condition == "fair"
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_upsert_tape_syncs_barcode_edition_and_storage_location(self, app):
        from db.database import get_db
        from api.mobile_auth import require_any_auth

        existing = _make_tape(id="tape1")
        db = _make_db(single=existing)

        async def override_db():
            yield db

        async def override_session():
            return MagicMock()

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[require_any_auth] = override_session
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.put(
                    "/api/catalog/tapes/tape1",
                    json={
                        "title": "Updated Tape",
                        "barcode": "012345678905",
                        "edition": "Collector's Edition",
                        "storageType": "Box",
                        "storageId": "MED0002",
                    },
                )
            assert resp.status_code == 200
            assert existing.barcode == "012345678905"
            assert existing.edition == "Collector's Edition"
            assert existing.storage_type == "Box"
            assert existing.storage_id == "MED0002"
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_search_tapes_by_barcode(self, app, signed_in):
        from db.database import get_db

        tape = _make_tape()
        db = _make_db(rows=[tape])

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/tapes/search?barcode=012345678905")
            assert resp.status_code == 200
            assert len(resp.json()) == 1
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_search_tapes_by_label(self, app, signed_in):
        from db.database import get_db

        tape = _make_tape()
        db = _make_db(rows=[tape])

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/tapes/search?tape_label=VHS_0001")
            assert resp.status_code == 200
            assert len(resp.json()) == 1
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_delete_tape(self, app):
        from db.database import get_db
        from api.mobile_auth import require_any_auth

        db = _make_db()

        async def override_db():
            yield db

        async def override_session():
            return MagicMock()

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[require_any_auth] = override_session
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.delete("/api/catalog/tapes/tape1")
            assert resp.status_code == 200
            assert resp.json()["deleted"] == "tape1"
            db.commit.assert_awaited_once()
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_list_tape_files(self, app, signed_in):
        from db.database import get_db

        f = _make_media_file(id="file2", tape_id="tape1")
        db = _make_db(rows=[f])

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/tapes/tape1/files")
            assert resp.status_code == 200
            data = resp.json()
            assert len(data) == 1
            assert data[0]["id"] == "file2"
        finally:
            app.dependency_overrides.clear()


# ===========================================================================
# Tape sets + tape media links (tape counterparts of disc-sets/disc_media_links)
# ===========================================================================

class TestTapeSetsAndLinks:
    @pytest.mark.asyncio
    async def test_list_tapes_in_set(self, app, signed_in):
        from db.database import get_db

        tape = _make_tape(id="tape1")
        db = _make_db(rows=[tape])

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/disc-sets/set1/tapes")
            assert resp.status_code == 200
            data = resp.json()
            assert len(data) == 1
            assert data[0]["id"] == "tape1"
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_list_tape_links_empty(self, app, signed_in):
        from db.database import get_db

        db = _make_db(rows=[])

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/tapes/tape1/links")
            assert resp.status_code == 200
            assert resp.json() == []
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_add_tape_link(self, app):
        from db.database import get_db
        from api.mobile_auth import require_any_auth

        tape_check = MagicMock()
        tape_check.scalar_one_or_none.return_value = "tape1"
        existing_link = MagicMock()
        existing_link.scalar_one_or_none.return_value = None

        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[tape_check, existing_link])
        db.add = MagicMock()
        db.commit = AsyncMock()

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        app.dependency_overrides[require_any_auth] = lambda: None
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.post(
                    "/api/catalog/tapes/tape1/links",
                    json={"mediaType": "movie", "mediaId": "movie1"},
                )
            assert resp.status_code == 200
            data = resp.json()
            assert data == {"tapeId": "tape1", "mediaType": "movie", "mediaId": "movie1"}
            # Idempotent INSERT ... ON CONFLICT DO NOTHING, not check-then-add.
            db.add.assert_not_called()
            assert db.execute.await_count == 2
            db.commit.assert_awaited_once()
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_add_tape_link_tape_not_found(self, app):
        from db.database import get_db
        from api.mobile_auth import require_any_auth

        tape_check = MagicMock()
        tape_check.scalar_one_or_none.return_value = None

        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[tape_check])

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        app.dependency_overrides[require_any_auth] = lambda: None
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.post(
                    "/api/catalog/tapes/missing-tape/links",
                    json={"mediaType": "movie", "mediaId": "movie1"},
                )
            assert resp.status_code == 404
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_remove_tape_link(self, app):
        from db.database import get_db
        from api.mobile_auth import require_any_auth

        db = _make_db()

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        app.dependency_overrides[require_any_auth] = lambda: None
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.delete("/api/catalog/tapes/tape1/links/movie/movie1")
            assert resp.status_code == 200
            assert resp.json()["deleted"] is True
        finally:
            app.dependency_overrides.clear()


# ===========================================================================
# Reverse lookup: Media -> Discs/Tapes
# ===========================================================================

class TestMediaDiscsAndTapes:
    @pytest.mark.asyncio
    async def test_invalid_media_type_rejected(self, app, signed_in):
        from db.database import get_db

        db = _make_db()

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/media/disc/xyz/discs")
            assert resp.status_code == 400
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_returns_linked_disc_and_legacy_tape_with_storage_and_counts(self, app, signed_in):
        """A disc reached via disc_media_links, and a tape reached only via
        the legacy raw_data.mediaId scalar — both should come back with
        storage location (from the dedicated columns, not raw_data) and a
        real linkedFileCount."""
        from db.database import get_db

        disc = _make_disc(id="disc1", title="Linked Disc")
        disc.storage_type = "Box"
        disc.storage_id = "MED0001"

        tape = _make_tape(id="tape1", title="Legacy Tape")
        tape.storage_type = None
        tape.storage_id = None

        linked_disc_ids_result = MagicMock()
        linked_disc_ids_result.scalars.return_value.all.return_value = ["disc1"]
        discs_result = MagicMock()
        discs_result.scalars.return_value.all.return_value = [disc]

        linked_tape_ids_result = MagicMock()
        linked_tape_ids_result.scalars.return_value.all.return_value = []
        tapes_result = MagicMock()
        tapes_result.scalars.return_value.all.return_value = [tape]

        disc_counts_result = MagicMock()
        disc_counts_result.all.return_value = [("disc1", 2)]
        tape_counts_result = MagicMock()
        tape_counts_result.all.return_value = []

        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[
            linked_disc_ids_result, discs_result,
            linked_tape_ids_result, tapes_result,
            disc_counts_result, tape_counts_result,
        ])

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/media/movie/movie1/discs")
            assert resp.status_code == 200
            data = resp.json()
            assert len(data["discs"]) == 1
            assert data["discs"][0]["id"] == "disc1"
            assert data["discs"][0]["storageType"] == "Box"
            assert data["discs"][0]["storageId"] == "MED0001"
            assert data["discs"][0]["linkedFileCount"] == 2
            assert len(data["tapes"]) == 1
            assert data["tapes"][0]["id"] == "tape1"
            assert data["tapes"][0]["storageType"] is None
            assert data["tapes"][0]["linkedFileCount"] == 0
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_no_matches_returns_empty_lists_without_count_queries(self, app, signed_in):
        from db.database import get_db

        empty_ids = MagicMock()
        empty_ids.scalars.return_value.all.return_value = []
        empty_rows = MagicMock()
        empty_rows.scalars.return_value.all.return_value = []

        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[empty_ids, empty_rows, empty_ids, empty_rows])

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/media/series/series1/discs")
            assert resp.status_code == 200
            assert resp.json() == {"discs": [], "tapes": []}
            assert db.execute.await_count == 4
        finally:
            app.dependency_overrides.clear()


# ===========================================================================
# Media file connect/disconnect
# ===========================================================================

class TestMediaFileLinking:
    @pytest.mark.asyncio
    async def test_search_media_files_by_name(self, app, signed_in):
        from db.database import get_db

        f = _make_media_file()
        db = _make_db(rows=[f])

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/media-files/search?q=Test")
            assert resp.status_code == 200
            data = resp.json()
            assert len(data) == 1
            assert data[0]["fileName"] == "Test File.mkv"
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_search_media_files_no_filters_returns_recent(self, app, signed_in):
        """No q/unlinked filters still returns a (capped) list, not an error —
        unlike search_discs/search_tapes this endpoint has a useful default
        browse view for the 'connect a file' picker."""
        from db.database import get_db

        f = _make_media_file()
        db = _make_db(rows=[f])

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/media-files/search")
            assert resp.status_code == 200
            assert len(resp.json()) == 1
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_link_media_file_requires_auth(self, app):
        from db.database import get_db

        db = _make_db()

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.patch("/api/catalog/media-files/file1/link", json={"discId": "disc1"})
            assert resp.status_code == 401
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_link_media_file_not_found(self, app):
        from db.database import get_db
        from api.mobile_auth import require_any_auth

        db = _make_db(single=None)

        async def override_db():
            yield db

        async def override_session():
            return MagicMock()

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[require_any_auth] = override_session
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.patch("/api/catalog/media-files/missing/link", json={"discId": "disc1"})
            assert resp.status_code == 404
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_connect_file_to_disc(self, app):
        from db.database import get_db
        from api.mobile_auth import require_any_auth

        media_file = _make_media_file()
        # First execute(): find the media file. Second: load the disc.
        disc = MagicMock()
        disc.id = "disc1"
        disc.set_id = "release1"
        db = _make_sequential_db(media_file, disc)

        async def override_db():
            yield db

        async def override_session():
            return MagicMock()

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[require_any_auth] = override_session
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.patch("/api/catalog/media-files/file1/link", json={"discId": "disc1"})
            assert resp.status_code == 200
            assert media_file.disc_id == "disc1"
            assert media_file.tape_id is None
            # The disc decides the release.
            assert media_file.release_id == "release1"
            assert media_file.source_kind == "disc"
            db.commit.assert_awaited_once()
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_connect_file_to_nonexistent_disc_returns_404(self, app):
        from db.database import get_db
        from api.mobile_auth import require_any_auth

        media_file = _make_media_file()
        db = _make_sequential_db(media_file, None)  # disc lookup returns nothing

        async def override_db():
            yield db

        async def override_session():
            return MagicMock()

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[require_any_auth] = override_session
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.patch("/api/catalog/media-files/file1/link", json={"discId": "missing-disc"})
            assert resp.status_code == 404
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_disconnect_file_from_disc(self, app):
        from db.database import get_db
        from api.mobile_auth import require_any_auth

        media_file = _make_media_file(disc_id="disc1")
        db = _make_sequential_db(media_file)  # discId is null, no existence check needed

        async def override_db():
            yield db

        async def override_session():
            return MagicMock()

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[require_any_auth] = override_session
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.patch("/api/catalog/media-files/file1/link", json={"discId": None})
            assert resp.status_code == 200
            assert media_file.disc_id is None
            db.commit.assert_awaited_once()
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_connect_file_to_tape_clears_disc(self, app):
        """A file only comes from one physical source — connecting to a tape
        clears any existing disc link."""
        from db.database import get_db
        from api.mobile_auth import require_any_auth

        media_file = _make_media_file(disc_id="old-disc")
        db = _make_sequential_db(media_file, "tape1")

        async def override_db():
            yield db

        async def override_session():
            return MagicMock()

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[require_any_auth] = override_session
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.patch("/api/catalog/media-files/file1/link", json={"tapeId": "tape1"})
            assert resp.status_code == 200
            assert media_file.tape_id == "tape1"
            assert media_file.disc_id is None
        finally:
            app.dependency_overrides.clear()


# ===========================================================================
# require_any_auth accepts a bearer token with no cookie
# (mobile-auth integration seam most likely to regress silently)
# ===========================================================================


class TestMobileTokenAuthOnCatalogRoutes:
    @pytest.mark.asyncio
    async def test_delete_disc_accepts_bearer_token_without_cookie(self, app):
        from db.database import get_db

        # The mocked db returns this row for *any* select() — including
        # require_any_auth's MobileToken lookup — so its shape only needs
        # to be truthy and settable, not a real MobileToken.
        token_row = MagicMock()
        db = _make_db(single=token_row)

        async def override_db():
            yield db

        app.dependency_overrides[get_db] = override_db
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.delete(
                    "/api/catalog/discs/disc1",
                    headers={"Authorization": "Bearer a-valid-mobile-token"},
                )
            assert resp.status_code == 200
            assert resp.json()["deleted"] == "disc1"
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_delete_disc_with_no_auth_at_all_returns_401(self, app):
        from db.database import get_db

        db = _make_db(single=None)

        async def override_db():
            yield db

        app.dependency_overrides[get_db] = override_db
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.delete("/api/catalog/discs/disc1")
            assert resp.status_code == 401
        finally:
            app.dependency_overrides.clear()


# ===========================================================================
# Inventory: link-source after organize, and the file DTO superset
# ===========================================================================

class TestLinkSourceAndFileDto:
    ORIGINAL_KEYS = [
        "id", "fileName", "filePath", "fileSize", "detectedMediaType",
        "assignmentStatus", "targetPath", "organizationStatus", "createdAt",
    ]

    @pytest.mark.asyncio
    async def test_late_link_source_attaches_the_disc_to_the_organized_row(self, app, monkeypatch):
        from datetime import datetime, timezone
        from db.database import get_db
        from db.models import IngestOperation, MediaFile
        from tests.fake_db import FakeSession

        organized = MediaFile(
            id="organized", file_path="/ark/media/jellyfin/Movies/A (2000)/A (2000).mkv", file_name="A (2000).mkv",
        )
        session = FakeSession([
            organized,
            IngestOperation(id="o1", op="move", src="/ark/media/ingest/rip/title_t00.mkv", dst=organized.file_path,
                            status="done", undone_at=None, created_at=datetime(2026, 1, 1, tzinfo=timezone.utc)),
        ])
        monkeypatch.setattr("services.media_file_index._default_exists", lambda path: False)

        async def override_db():
            yield session

        app.dependency_overrides[get_db] = override_db
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.post("/api/catalog/link-source", json={
                    "filePaths": ["/ark/media/ingest/rip/title_t00.mkv"], "discId": "disc-1",
                })
            assert resp.status_code == 200
            assert organized.disc_id == "disc-1"
            assert len(session.all_of(MediaFile)) == 1  # no orphan at the ingest path
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_link_source_before_organize_creates_the_row_at_the_ingest_path(self, app, monkeypatch):
        from db.database import get_db
        from db.models import MediaFile
        from tests.fake_db import FakeSession

        session = FakeSession()
        monkeypatch.setattr("services.media_file_index._default_exists", lambda path: True)

        async def override_db():
            yield session

        app.dependency_overrides[get_db] = override_db
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.post("/api/catalog/link-source", json={
                    "filePaths": ["/ark/media/ingest/rip/title_t00.mkv"], "tapeId": "tape-1",
                })
            assert resp.status_code == 200
            (row,) = session.all_of(MediaFile)
            assert row.file_path == "/ark/media/ingest/rip/title_t00.mkv"
            assert row.file_name == "title_t00.mkv" and row.tape_id == "tape-1"
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_disc_files_keep_the_original_nine_keys_and_gain_inventory_fields(self, app, signed_in):
        from db.database import get_db

        row = _make_media_file(disc_id="disc1")
        row.video_codec = "HEVC"
        row.resolution_category = "4K"
        db = _make_db(rows=[row])

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/api/catalog/discs/disc1/files")
            assert resp.status_code == 200
            dto = resp.json()[0]
            assert list(dto)[:9] == self.ORIGINAL_KEYS
            assert dto["fileName"] == "Test File.mkv" and dto["fileSize"] == 123456789
            assert dto["createdAt"] is None
            assert dto["videoCodec"] == "HEVC" and dto["resolutionCategory"] == "4K"
            assert dto["discId"] == "disc1" and dto["disc"] is None and dto["tape"] is None
        finally:
            app.dependency_overrides.clear()
