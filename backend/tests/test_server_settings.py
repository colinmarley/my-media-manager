"""Settings > Server (api/server_settings.py, services/server_settings.py). No database: app_config
is a small in-memory stand-in, and the sign-in is overridden."""

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

from config.settings import settings
from services import server_settings


class _Row:
    def __init__(self, key, value):
        self.key, self.value = key, value


class FakeDb:
    """Just enough of an AsyncSession for app_config reads and writes."""

    def __init__(self, rows=None):
        self.rows = dict(rows or {})
        self.commit = AsyncMock()

    async def execute(self, statement):
        key = statement.whereclause.right.value
        result = MagicMock()
        result.scalar_one_or_none.return_value = (
            self.rows[key] if key in self.rows else None
        )
        return result

    def add(self, row):
        self.rows[row.key] = row

    def stored(self):
        row = self.rows.get(server_settings.CONFIG_KEY)
        return json.loads(row.value) if row else None


@pytest.fixture(autouse=True)
def _restore_settings(monkeypatch):
    # Depends on monkeypatch so it is torn down first: the snapshot goes back, then monkeypatch's.
    server_settings.reset_for_tests()
    yield
    server_settings.reset_for_tests()


@pytest.fixture()
def db():
    return FakeDb({"password_hash": _Row("password_hash", "$2b$hash")})


@pytest.fixture()
def app(db):
    from api.mobile_auth import require_any_auth
    from db.database import get_db
    from main import app as fastapi_app

    async def _signed_in():
        return object()

    async def _db():
        yield db

    fastapi_app.dependency_overrides[require_any_auth] = _signed_in
    fastapi_app.dependency_overrides[get_db] = _db
    yield fastapi_app
    fastapi_app.dependency_overrides.clear()


def _row(report, key):
    return next(r for r in report["settings"] if r["key"] == key)


# ---------------------------------------------------------------------------
# the service
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("key, value", [
    ("retention_ingress_history_days", 0),
    ("retention_ingress_history_days", 3651),
    ("retention_completed_queue_days", -1),
    ("retention_gone_queue_days", 5000),
    ("inventory_interval_minutes", 5),
    ("ingress_missing_sweep_interval_seconds", 30),
    ("session_length_hours", 0),
    ("session_length_hours", 9000),
    ("session_length_hours", "24"),
    ("session_length_hours", True),
    ("ingress_hold_rip_extras", "yes"),
    ("ingress_hold_rip_extras", 1),
    ("ingress_hold_rip_episodes", "no"),
    ("ingress_hold_rip_episodes", 0),
    ("omdb_api_key", "x"),
    ("database_url", "postgresql://x"),
])
def test_out_of_range_or_unknown_values_are_refused(key, value):
    with pytest.raises(server_settings.InvalidSetting):
        server_settings.validate(key, value)


@pytest.mark.parametrize("key, value", [
    ("retention_ignored_queue_days", 0),
    ("retention_deleted_records_days", 0),
    ("ingress_missing_sweep_interval_seconds", 0),
    ("ingress_missing_sweep_interval_seconds", 60),
    ("inventory_interval_minutes", 10080),
    ("session_length_hours", 1),
    ("ingress_hold_rip_extras", False),
    ("ingress_hold_rip_episodes", False),
])
def test_values_in_range_are_taken(key, value):
    assert server_settings.validate(key, value) == value


def test_the_refusal_says_the_range():
    with pytest.raises(server_settings.InvalidSetting) as caught:
        server_settings.validate("retention_gone_queue_days", 9999)
    assert str(caught.value) == (
        "Inbox items whose file is gone must be between 1 and 3650 days, or 0 (never deleted)."
    )


def test_save_applies_at_once_and_reset_puts_the_server_default_back(monkeypatch):
    monkeypatch.setattr(settings, "session_expiry_hours", 168)
    monkeypatch.setattr(settings, "retention_deleted_records_days", 180)
    db = FakeDb()
    asyncio.run(server_settings.save(db, {"session_length_hours": 12, "retention_deleted_records_days": 30}))
    assert settings.session_expiry_hours == 12
    assert settings.retention_deleted_records_days == 30
    assert db.stored() == {"session_length_hours": 12, "retention_deleted_records_days": 30}
    assert server_settings.server_default("session_length_hours") == 168

    asyncio.run(server_settings.save(db, {"session_length_hours": None}))
    assert settings.session_expiry_hours == 168
    assert db.stored() == {"retention_deleted_records_days": 30}
    assert "session_length_hours" not in server_settings.saved()


def test_one_bad_value_saves_nothing(monkeypatch):
    monkeypatch.setattr(settings, "inventory_interval_minutes", 360)
    db = FakeDb()
    with pytest.raises(server_settings.InvalidSetting):
        asyncio.run(server_settings.save(db, {"inventory_interval_minutes": 60, "session_length_hours": 0}))
    assert settings.inventory_interval_minutes == 360
    assert db.stored() is None


def test_saved_values_are_applied_at_startup_and_bad_ones_skipped(monkeypatch):
    monkeypatch.setattr(settings, "ingress_hold_rip_extras", True)
    monkeypatch.setattr(settings, "inventory_interval_minutes", 360)
    db = FakeDb({server_settings.CONFIG_KEY: _Row(server_settings.CONFIG_KEY, json.dumps({
        "ingress_hold_rip_extras": False, "inventory_interval_minutes": 1, "gone": 3,
    }))})
    applied = asyncio.run(server_settings.apply_saved(db))
    assert applied == {"ingress_hold_rip_extras": False}
    assert settings.ingress_hold_rip_extras is False
    assert settings.inventory_interval_minutes == 360


def test_the_episode_hold_is_a_toggle_beside_the_extras_one(monkeypatch):
    keys = [s.key for s in server_settings.SERVER_SETTINGS]
    assert keys.index("ingress_hold_rip_episodes") == keys.index("ingress_hold_rip_extras") + 1
    setting = server_settings.BY_KEY["ingress_hold_rip_episodes"]
    assert (setting.group, setting.kind) == ("Inbox", "bool")
    assert type(settings).model_fields["ingress_hold_rip_episodes"].default is True
    monkeypatch.setattr(settings, "ingress_hold_rip_episodes", True)
    db = FakeDb()
    asyncio.run(server_settings.save(db, {"ingress_hold_rip_episodes": False}))
    assert settings.ingress_hold_rip_episodes is False
    assert db.stored() == {"ingress_hold_rip_episodes": False}
    asyncio.run(server_settings.save(db, {"ingress_hold_rip_episodes": None}))
    assert settings.ingress_hold_rip_episodes is True


def test_sweep_timer_off_at_startup_needs_a_restart_to_start(monkeypatch):
    monkeypatch.setattr(settings, "ingress_missing_sweep_interval_seconds", 600)
    server_settings.note_sweep_started(600)
    assert server_settings.restart_needed("ingress_missing_sweep_interval_seconds") is False
    server_settings.note_sweep_started(0)
    assert server_settings.restart_needed("ingress_missing_sweep_interval_seconds") is True
    monkeypatch.setattr(settings, "ingress_missing_sweep_interval_seconds", 0)
    assert server_settings.restart_needed("ingress_missing_sweep_interval_seconds") is False


def test_the_library_check_loop_reads_the_interval_after_each_scan(monkeypatch):
    from services import library_inventory_service as inventory

    waits = []
    monkeypatch.setattr(settings, "inventory_interval_minutes", 60)

    service = MagicMock()
    service.is_running = False

    intervals = iter([30, 45])

    async def _scan():
        # As if Settings > Server changed it while the scan ran.
        settings.inventory_interval_minutes = next(intervals)

    service.run_scan = _scan

    async def fake_sleep(seconds):
        waits.append(seconds)
        if len(waits) >= 3:
            raise asyncio.CancelledError()

    monkeypatch.setattr(inventory.asyncio, "sleep", fake_sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(inventory.run_inventory_loop(service, initial_delay_seconds=1))
    assert waits == [1, 30 * 60, 45 * 60]


# ---------------------------------------------------------------------------
# the routes
# ---------------------------------------------------------------------------


def test_routes_need_sign_in():
    from api import server_settings as route_module
    from api.mobile_auth import require_any_auth

    assert any(dep.dependency is require_any_auth for dep in route_module.router.dependencies)


@pytest.mark.asyncio
async def test_get_shows_values_sources_and_no_secrets(app, monkeypatch):
    monkeypatch.setattr(settings, "omdb_api_key", "omdb-secret-value")
    monkeypatch.setattr(settings, "tmdb_api_key", "")
    monkeypatch.setattr(settings, "ripper_service_token", "ripper-secret-value")
    monkeypatch.setattr(settings, "disc_ripper_url", "http://user:pw-secret@ripper.example:8083")
    monkeypatch.setattr(settings, "localai_url", "http://vision.example:8080")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/api/settings/server")
    assert resp.status_code == 200
    body = resp.json()
    text = resp.text
    for secret in ("omdb-secret-value", "ripper-secret-value", "pw-secret", "$2b$hash", settings.database_url):
        assert secret not in text

    keys = [r["key"] for r in body["settings"]]
    assert keys == [s.key for s in server_settings.SERVER_SETTINGS]
    session = _row(body, "session_length_hours")
    assert session["value"] == settings.session_expiry_hours
    assert session["source"] == "default"
    assert session["envVar"] == "MEDIA_LIBRARY_SESSION_EXPIRY_HOURS"

    read_only = {r["key"]: r for r in body["readOnly"]}
    assert read_only["disc_ripper_url"]["value"] == "http://***@ripper.example:8083"
    assert read_only["localai_url"]["value"] == "http://vision.example:8080"
    assert read_only["localai_url"]["note"] == "Set on the server"

    secrets = {r["key"]: r for r in body["secrets"]}
    assert set(secrets["omdb_api_key"]) == {"key", "label", "set", "onStatusTab"}
    assert secrets["omdb_api_key"]["set"] is True and secrets["omdb_api_key"]["onStatusTab"] is True
    assert secrets["tmdb_api_key"]["set"] is False
    assert secrets["passphrase"]["set"] is True
    assert secrets["ripper_service_token"]["set"] is True


@pytest.mark.asyncio
async def test_patch_saves_applies_and_resets(app, db, monkeypatch):
    monkeypatch.setattr(settings, "retention_completed_queue_days", 90)
    monkeypatch.setattr(settings, "ingress_hold_rip_extras", True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        saved = await client.patch("/api/settings/server", json={"values": {
            "retention_completed_queue_days": 30, "ingress_hold_rip_extras": False,
        }})
        assert saved.status_code == 200
        row = _row(saved.json(), "retention_completed_queue_days")
        assert (row["value"], row["default"], row["source"]) == (30, 90, "saved")
        assert settings.retention_completed_queue_days == 30
        assert settings.ingress_hold_rip_extras is False

        reset = await client.patch("/api/settings/server", json={"values": {"retention_completed_queue_days": None}})
        row = _row(reset.json(), "retention_completed_queue_days")
        assert (row["value"], row["source"]) == (90, "default")
    assert db.stored() == {"ingress_hold_rip_extras": False}


@pytest.mark.asyncio
@pytest.mark.parametrize("values, detail", [
    ({"session_length_hours": 0}, "Session length must be between 1 and 8760 hours."),
    ({"ripper_service_token": "x"}, "There is no server setting called ripper_service_token."),
    ({}, "Nothing to change."),
])
async def test_patch_refuses_bad_values_in_words(app, values, detail):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.patch("/api/settings/server", json={"values": values})
    assert resp.status_code == 422
    assert resp.json()["detail"] == detail


@pytest.mark.asyncio
async def test_notes_say_when_a_setting_does_nothing(app, monkeypatch):
    monkeypatch.setattr(settings, "retention_enabled", True)
    monkeypatch.setattr(settings, "retention_closed_queue_enabled", False)
    monkeypatch.setattr(settings, "inventory_enabled", False)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        body = (await client.get("/api/settings/server")).json()
    assert _row(body, "retention_completed_queue_days")["note"] is None
    assert "only counted" in _row(body, "retention_gone_queue_days")["note"]
    assert "schedule is off" in _row(body, "inventory_interval_minutes")["note"]
