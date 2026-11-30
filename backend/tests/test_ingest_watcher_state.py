"""The watcher's on/off survives a restart, and the pause it causes is reported (D8).

Stopping the watcher (new-file detection) pauses automatic matching and filing of the items
already queued; GET /queue/status and the watcher routes now say so in ``processing``. The
Postgres tests run when INGRESS_TRIAGE_TEST_DATABASE_URL is set.
"""

import asyncio
import json
import os
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

from api import ingress_operations
from api.ingress_operations import (
    PROCESSING_OFF,
    PROCESSING_PAUSED_WATCHER_DOWN,
    PROCESSING_PAUSED_WATCHER_STOPPED,
    WATCHER_ENABLED_KEY,
    processing_state,
    watcher_wanted_at_startup,
)

TEST_DB_URL = os.environ.get("INGRESS_TRIAGE_TEST_DATABASE_URL")
integration = pytest.mark.skipif(not TEST_DB_URL, reason="INGRESS_TRIAGE_TEST_DATABASE_URL not set")


class _Watcher:
    def __init__(self, running):
        self.is_running = running
        self.started = []

    def start_watching(self, ingress_paths=None, use_polling=None, recursive=None):
        self.is_running = True
        self.started.append(ingress_paths)
        return self.get_status()

    def stop_watching(self):
        self.is_running = False
        return self.get_status()

    def get_status(self):
        return {"is_running": self.is_running, "watched_paths": [], "pending_count": 0, "queue_count": 0,
                "processed_event_count": 0}


class _RunningTask:
    def done(self):
        return False


def _state(watcher_running, should_run=None, task=True):
    return SimpleNamespace(
        file_watcher_service=_Watcher(watcher_running),
        _watcher_should_run=watcher_running if should_run is None else should_run,
        ingress_auto_processor_task=_RunningTask() if task else None,
    )


# ---------------------------------------------------------------------------
# what the status says
# ---------------------------------------------------------------------------


def test_processing_is_active_only_while_the_watcher_runs():
    assert processing_state(_state(True)) == {"active": True, "reason": None}
    assert processing_state(_state(False)) == {"active": False, "reason": PROCESSING_PAUSED_WATCHER_STOPPED}
    assert processing_state(_state(False, should_run=True)) == {
        "active": False, "reason": PROCESSING_PAUSED_WATCHER_DOWN,
    }
    assert processing_state(_state(True, task=False)) == {"active": False, "reason": PROCESSING_OFF}


@pytest.mark.asyncio
async def test_queue_and_watcher_status_report_the_pause(monkeypatch):
    from api.mobile_auth import require_any_auth
    from main import app

    class _Queue:
        def get_queue_status(self):
            return {"total": 2, "counts": {"pending": 2}, "recent": []}

    async def _signed_in():
        return object()

    saved = {name: getattr(app.state, name, None)
             for name in ("ingress_queue_service", "file_watcher_service", "ingress_auto_processor_task",
                          "_watcher_should_run")}
    app.state.ingress_queue_service = _Queue()
    app.state.file_watcher_service = _Watcher(False)
    app.state.ingress_auto_processor_task = _RunningTask()
    app.state._watcher_should_run = False
    app.dependency_overrides[require_any_auth] = _signed_in
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            queue = (await client.get("/api/ingress/queue/status")).json()["data"]
            watcher = (await client.get("/api/ingress/watcher/status")).json()["data"]
    finally:
        for name, value in saved.items():
            setattr(app.state, name, value)
        app.dependency_overrides.pop(require_any_auth, None)

    assert queue["counts"] == {"pending": 2}  # the existing shape is untouched
    assert queue["processing"] == {"active": False, "reason": PROCESSING_PAUSED_WATCHER_STOPPED}
    assert watcher["is_running"] is False and watcher["processing"]["active"] is False


@pytest.mark.asyncio
async def test_the_processor_loop_follows_the_reported_state(monkeypatch):
    import main

    calls = []

    class _Queue:
        def get_retry_candidate_ids(self, now=None):
            return []

        async def flush_unsaved_items(self):
            return 0

        async def process_next_item(self):
            calls.append(1)
            return None

    sleeps = {"n": 0}

    async def fake_sleep(seconds):
        sleeps["n"] += 1
        if sleeps["n"] >= 2:
            raise asyncio.CancelledError()

    monkeypatch.setattr(main.asyncio, "sleep", fake_sleep)
    for running, expected in ((False, 0), (True, 1)):
        calls.clear()
        sleeps["n"] = 0
        app = SimpleNamespace(state=SimpleNamespace(
            file_watcher_service=_Watcher(running), ingress_queue_service=_Queue(),
            _watcher_should_run=running,
        ))
        with pytest.raises(asyncio.CancelledError):
            await main.run_ingress_auto_processor(app)
        assert len(calls) >= expected and (expected or not calls)


# ---------------------------------------------------------------------------
# remembered across a restart
# ---------------------------------------------------------------------------


def test_startup_uses_the_saved_state_over_the_default(monkeypatch):
    monkeypatch.setattr(ingress_operations.settings, "ingress_auto_start_watcher", True)
    assert watcher_wanted_at_startup({}) is True
    assert watcher_wanted_at_startup({WATCHER_ENABLED_KEY: False}) is False
    monkeypatch.setattr(ingress_operations.settings, "ingress_auto_start_watcher", False)
    assert watcher_wanted_at_startup({WATCHER_ENABLED_KEY: True}) is True
    assert watcher_wanted_at_startup({WATCHER_ENABLED_KEY: "yes"}) is False  # junk falls back to the default


def test_lifespan_starts_the_watcher_from_the_saved_state():
    import inspect

    import main

    source = inspect.getsource(main.lifespan)
    assert "watcher_wanted_at_startup(persisted_ingress_config)" in source
    assert "if watcher_wanted and ingest_roots:" in source


def test_put_config_keeps_the_saved_watcher_state():
    """PUT /config merges over the stored dict; the watcher key must survive normalisation."""
    kept = ingress_operations.normalize_config_overrides({WATCHER_ENABLED_KEY: False, "autoAssignThreshold": 85})
    assert kept == {WATCHER_ENABLED_KEY: False, "autoAssignThreshold": 85}


async def _database():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from db.models import Base

    engine = create_async_engine(TEST_DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


@integration
@pytest.mark.integration
async def test_stop_and_start_are_saved_and_read_back_at_startup(tmp_path):
    from api.mobile_auth import require_any_auth
    from db.database import get_db
    from main import app
    from services import storage_paths

    engine, sessions = await _database()

    async def _db():
        async with sessions() as session:
            yield session

    async def _signed_in():
        return object()

    saved = {name: getattr(app.state, name, None)
             for name in ("file_watcher_service", "ingress_runtime_config", "_watcher_should_run",
                          "ingress_auto_processor_task")}
    app.state.file_watcher_service = _Watcher(True)
    app.state.ingress_runtime_config = {}
    app.state.ingress_auto_processor_task = _RunningTask()
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[require_any_auth] = _signed_in
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            stopped = (await client.post("/api/ingress/watcher/stop")).json()["data"]
            async with sessions() as session:
                after_stop = await storage_paths.load_persisted_config(session)
            started = (await client.post(
                "/api/ingress/watcher/start", json={"ingressPaths": [os.fspath(tmp_path)]},
            )).json()["data"]
            async with sessions() as session:
                after_start = await storage_paths.load_persisted_config(session)
    finally:
        for name, value in saved.items():
            setattr(app.state, name, value)
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(require_any_auth, None)
        await engine.dispose()

    assert stopped["state_saved"] is True
    assert stopped["processing"] == {"active": False, "reason": PROCESSING_PAUSED_WATCHER_STOPPED}
    assert after_stop[WATCHER_ENABLED_KEY] is False
    assert watcher_wanted_at_startup(after_stop) is False  # a restart now leaves it stopped
    assert started["state_saved"] is True and started["processing"]["active"] is True
    assert after_start[WATCHER_ENABLED_KEY] is True
    assert json.dumps(after_start)  # still the plain JSON dict PUT /config merges into
