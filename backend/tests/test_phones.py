"""
Phones signed in (Settings -> Security): list, remove one, remove all.

The route tests run real SQL against Postgres: set INGRESS_TRIAGE_TEST_DATABASE_URL
(a throwaway postgres:16). The access and last-used tests run anywhere.
"""

import os
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

TEST_DB_URL = os.environ.get("INGRESS_TRIAGE_TEST_DATABASE_URL")
integration = pytest.mark.skipif(not TEST_DB_URL, reason="INGRESS_TRIAGE_TEST_DATABASE_URL not set")


# ---------------------------------------------------------------------------
# Who may call the phone routes (no database needed)
# ---------------------------------------------------------------------------

def _empty_db():
    session = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    result.scalars.return_value.all.return_value = []
    session.execute = AsyncMock(return_value=result)
    session.commit = AsyncMock()
    return session


@pytest.fixture()
def anon_app():
    from db.database import get_db
    from main import app

    db = _empty_db()

    async def override():
        yield db

    app.dependency_overrides[get_db] = override
    try:
        yield app
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("method,path", [
    ("GET", "/api/auth/phones"),
    ("DELETE", "/api/auth/phones"),
    ("DELETE", "/api/auth/phones/abc"),
])
async def test_phone_routes_need_a_web_session(anon_app, method, path):
    async with AsyncClient(transport=ASGITransport(app=anon_app), base_url="http://test") as ac:
        anonymous = await ac.request(method, path)
        with_phone_token = await ac.request(method, path, headers={"Authorization": "Bearer some-phone-token"})
    assert anonymous.status_code == 401
    assert with_phone_token.status_code == 401


# ---------------------------------------------------------------------------
# last_used_at is written at most once per interval
# ---------------------------------------------------------------------------

async def test_last_used_is_not_written_on_every_request():
    from api.mobile_auth import LAST_USED_RESOLUTION, _note_use

    db = AsyncMock()
    row = MagicMock()
    recent = datetime.now(timezone.utc) - LAST_USED_RESOLUTION / 2
    row.last_used_at = recent
    await _note_use(row, db)
    assert row.last_used_at == recent
    db.commit.assert_not_awaited()

    row.last_used_at = datetime.now(timezone.utc) - LAST_USED_RESOLUTION * 2
    await _note_use(row, db)
    assert datetime.now(timezone.utc) - row.last_used_at < timedelta(seconds=5)
    db.commit.assert_awaited_once()

    row.last_used_at = None
    await _note_use(row, db)
    assert row.last_used_at is not None


# ---------------------------------------------------------------------------
# Routes, on Postgres
# ---------------------------------------------------------------------------

@pytest.fixture()
async def pg():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from db.database import get_db
    from db.models import Base
    from main import app

    engine = create_async_engine(TEST_DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def override():
        async with sessions() as session:
            yield session

    app.dependency_overrides[get_db] = override
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            yield ac, sessions
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


async def _seed(sessions):
    """A web session plus three active phones, one revoked and one expired."""
    from db.models import MobileToken, Session as DBSession

    now = datetime.now(timezone.utc)
    session_id = str(uuid.uuid4())
    tokens = {name: f"tok-{name}-{uuid.uuid4().hex}" for name in ("pixel", "iphone", "tablet", "old", "gone")}
    async with sessions() as db:
        db.add(DBSession(session_id=session_id, expires_at=now + timedelta(hours=1)))
        db.add(MobileToken(token=tokens["pixel"], device_name="Pixel", expires_at=now + timedelta(days=90),
                           last_used_at=now - timedelta(minutes=1)))
        db.add(MobileToken(token=tokens["iphone"], device_name="iPhone", expires_at=now + timedelta(days=30),
                           last_used_at=now - timedelta(days=3)))
        db.add(MobileToken(token=tokens["tablet"], device_name=None, expires_at=now + timedelta(days=10)))
        db.add(MobileToken(token=tokens["old"], device_name="Old", expires_at=now + timedelta(days=10),
                           revoked_at=now - timedelta(days=1)))
        db.add(MobileToken(token=tokens["gone"], device_name="Gone", expires_at=now - timedelta(days=1)))
        await db.commit()
    return {"session_id": session_id}, tokens


@integration
@pytest.mark.integration
async def test_list_shows_signed_in_phones_and_never_a_token(pg):
    client, sessions = pg
    cookies, tokens = await _seed(sessions)

    resp = await client.get("/api/auth/phones", cookies=cookies)
    assert resp.status_code == 200, resp.text
    phones = resp.json()
    assert [p["deviceName"] for p in phones] == ["Pixel", "iPhone", None]
    assert set(phones[0]) == {"id", "deviceName", "createdAt", "lastUsedAt", "expiresAt"}
    assert phones[0]["lastUsedAt"] and phones[2]["lastUsedAt"] is None
    raw = resp.text
    for token in tokens.values():
        assert token not in raw
    import hashlib
    for token in tokens.values():
        assert hashlib.sha256(token.encode()).hexdigest()[:24] not in raw


@integration
@pytest.mark.integration
async def test_removing_one_phone_signs_only_that_phone_out(pg):
    client, sessions = pg
    cookies, tokens = await _seed(sessions)
    pixel = {"Authorization": f"Bearer {tokens['pixel']}"}
    iphone = {"Authorization": f"Bearer {tokens['iphone']}"}
    assert (await client.get("/api/mobile/me", headers=pixel)).status_code == 200
    assert (await client.get("/api/activity", headers=pixel)).status_code == 200

    phones = (await client.get("/api/auth/phones", cookies=cookies)).json()
    pixel_id = next(p["id"] for p in phones if p["deviceName"] == "Pixel")
    resp = await client.delete(f"/api/auth/phones/{pixel_id}", cookies=cookies)
    assert resp.status_code == 200 and resp.json() == {"removed": 1}

    assert (await client.get("/api/mobile/me", headers=pixel)).status_code == 401
    assert (await client.get("/api/activity", headers=pixel)).status_code == 401
    assert (await client.get("/api/activity", headers=iphone)).status_code == 200
    remaining = [p["deviceName"] for p in (await client.get("/api/auth/phones", cookies=cookies)).json()]
    assert remaining == ["iPhone", None]

    again = await client.delete(f"/api/auth/phones/{pixel_id}", cookies=cookies)
    assert again.status_code == 404
    assert "Refresh" in again.json()["detail"]


@integration
@pytest.mark.integration
async def test_remove_all_signs_every_phone_out_and_keeps_the_web_session(pg):
    client, sessions = pg
    cookies, tokens = await _seed(sessions)

    resp = await client.delete("/api/auth/phones", cookies=cookies)
    assert resp.status_code == 200 and resp.json() == {"removed": 3}
    for name in ("pixel", "iphone", "tablet"):
        headers = {"Authorization": f"Bearer {tokens[name]}"}
        assert (await client.get("/api/activity", headers=headers)).status_code == 401
    assert (await client.get("/api/auth/phones", cookies=cookies)).json() == []
    assert (await client.get("/api/auth/me", cookies=cookies)).status_code == 200
    assert (await client.delete("/api/auth/phones", cookies=cookies)).json() == {"removed": 0}


@integration
@pytest.mark.integration
async def test_a_phone_token_cannot_list_or_remove_phones(pg):
    client, sessions = pg
    _cookies, tokens = await _seed(sessions)
    headers = {"Authorization": f"Bearer {tokens['pixel']}"}
    assert (await client.get("/api/auth/phones", headers=headers)).status_code == 401
    assert (await client.delete("/api/auth/phones", headers=headers)).status_code == 401
    assert (await client.get("/api/mobile/me", headers=headers)).status_code == 200
