"""GET /api/tape-ingest/availability: whether "Capture a tape" shows in the web sidebar."""

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

from config.settings import settings
from db.models import Tape, TapeSession
from tests.fake_db import FakeSession


@pytest.fixture()
def app(monkeypatch):
    from main import app as fastapi_app
    monkeypatch.setattr(settings, "tape_ingest_ingress_folder", "")
    yield fastapi_app
    fastapi_app.dependency_overrides.clear()


async def _get(app, session, authed=True):
    from db.database import get_db
    from api.mobile_auth import require_any_auth

    async def override_db():
        yield session

    app.dependency_overrides[get_db] = override_db
    if authed:
        async def override_auth():
            return MagicMock()
        app.dependency_overrides[require_any_auth] = override_auth
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        return await ac.get("/api/tape-ingest/availability")


async def test_not_in_use_without_folder_tapes_or_sessions(app):
    resp = await _get(app, FakeSession())
    assert resp.status_code == 200
    assert resp.json() == {"inUse": False, "folderSet": False, "hasTapes": False, "hasSessions": False}


async def test_a_folder_a_tape_or_a_session_turns_it_on(app, monkeypatch):
    assert (await _get(app, FakeSession([Tape(id="t1", title="Home video", raw_data={})]))).json()["inUse"] is True
    session = FakeSession([TapeSession(id="s1", created_at=datetime(2026, 1, 1, tzinfo=timezone.utc))])
    body = (await _get(app, session)).json()
    assert body["inUse"] is True and body["hasSessions"] is True
    monkeypatch.setattr(settings, "tape_ingest_ingress_folder", "/tapes")
    body = (await _get(app, FakeSession())).json()
    assert body["inUse"] is True and body["folderSet"] is True


async def test_requires_sign_in(app):
    resp = await _get(app, FakeSession(), authed=False)
    assert resp.status_code == 401
