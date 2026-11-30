"""GET /api/system/setup and PUT /api/system/setup/checklist: the Home checklist's server side.

No database needed: the routes run with the sign-in overridden and a stand-in session that
keeps the one app_config row in memory.
"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

from config.settings import settings
from services import connection_checks


class _ConfigRows:
    """A stand-in AsyncSession holding app_config rows by key."""

    def __init__(self, rows=None):
        self.rows = dict(rows or {})
        self.commit = AsyncMock()

    async def execute(self, statement):
        key = statement.whereclause.right.value
        row = self.rows.get(key)
        result = MagicMock()
        result.scalar_one_or_none.return_value = row
        return result

    def add(self, row):
        self.rows[row.key] = row


@pytest.fixture()
def app_with_db():
    from api.mobile_auth import require_any_auth
    from db.database import get_db
    from main import app

    db = _ConfigRows()

    async def _signed_in():
        return object()

    async def _db():
        yield db

    app.dependency_overrides[require_any_auth] = _signed_in
    app.dependency_overrides[get_db] = _db
    yield app, db
    app.dependency_overrides.clear()


@pytest.fixture()
def folders(monkeypatch):
    state = {"ingest": connection_checks.OK, "library": connection_checks.OK}

    async def _ingest():
        return connection_checks.CheckResult(state["ingest"], detail="/somewhere/private")

    async def _library():
        return connection_checks.CheckResult(state["library"], detail="/somewhere/private")

    monkeypatch.setattr(connection_checks, "check_ingest_folders", _ingest)
    monkeypatch.setattr(connection_checks, "check_library_folder", _library)
    return state


def test_setup_routes_need_sign_in():
    from api import system_status
    from api.mobile_auth import require_any_auth

    paths = {getattr(route, "path", "") for route in system_status.router.routes}
    assert {"/api/system/setup", "/api/system/setup/checklist"} <= paths
    assert any(dep.dependency is require_any_auth for dep in system_status.router.dependencies)


@pytest.mark.asyncio
async def test_setup_reports_each_step_as_a_plain_boolean(app_with_db, folders, monkeypatch):
    app, _db = app_with_db
    monkeypatch.setattr(settings, "omdb_api_key", "")
    monkeypatch.setattr(settings, "tmdb_api_key", "a-secret-key")
    monkeypatch.setattr(settings, "disc_ripper_url", "")
    folders["library"] = connection_checks.UNREACHABLE

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/system/setup")

    assert response.status_code == 200
    body = response.json()
    assert body == {
        "ingestFolder": True,
        "libraryFolder": False,
        "metadataKey": True,
        "ripperConfigured": False,
        "checklistDismissed": False,
    }
    # Booleans only: never a key, a path or an address.
    assert "a-secret-key" not in response.text and "/somewhere" not in response.text


@pytest.mark.asyncio
async def test_no_metadata_key_and_a_missing_folder(app_with_db, folders, monkeypatch):
    app, _db = app_with_db
    monkeypatch.setattr(settings, "omdb_api_key", "")
    monkeypatch.setattr(settings, "tmdb_api_key", "")
    monkeypatch.setattr(settings, "disc_ripper_url", "http://ripper.test")
    folders["ingest"] = connection_checks.NOT_CONFIGURED

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        body = (await client.get("/api/system/setup")).json()

    assert body["ingestFolder"] is False
    assert body["metadataKey"] is False
    assert body["ripperConfigured"] is True


@pytest.mark.asyncio
async def test_dismissing_the_checklist_is_remembered_and_keeps_other_preferences(app_with_db, folders):
    from db.models import AppConfig

    app, db = app_with_db
    db.rows["ui_preferences"] = AppConfig(key="ui_preferences", value=json.dumps({"other": 1}))

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        put = await client.put("/api/system/setup/checklist", json={"dismissed": True})
        after = (await client.get("/api/system/setup")).json()

    assert put.status_code == 200 and put.json() == {"checklistDismissed": True}
    assert after["checklistDismissed"] is True
    assert json.loads(db.rows["ui_preferences"].value) == {"other": 1, "homeChecklistDismissed": True}
    db.commit.assert_awaited()


@pytest.mark.asyncio
async def test_first_dismissal_creates_the_row_and_can_be_undone(app_with_db, folders):
    app, db = app_with_db

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        await client.put("/api/system/setup/checklist", json={"dismissed": True})
        assert "ui_preferences" in db.rows
        await client.put("/api/system/setup/checklist", json={"dismissed": False})
        body = (await client.get("/api/system/setup")).json()
        bad = await client.put("/api/system/setup/checklist", json={})

    assert body["checklistDismissed"] is False
    assert bad.status_code == 422


@pytest.mark.asyncio
async def test_unreadable_stored_preferences_count_as_none():
    from api.system_status import load_ui_preferences
    from db.models import AppConfig

    db = _ConfigRows({"ui_preferences": AppConfig(key="ui_preferences", value="not json")})
    assert await load_ui_preferences(db) == {}
    db = _ConfigRows({"ui_preferences": SimpleNamespace(key="ui_preferences", value="[1, 2]")})
    assert await load_ui_preferences(db) == {}
