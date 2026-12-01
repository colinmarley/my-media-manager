"""Every catalog read needs a sign-in, like the routers main.py includes with
SIGNED_IN (web session cookie or phone bearer token).

The routes are enumerated from the routers themselves, so a GET added later
is covered without editing this file. The few catalog routes disc-ripper-service
calls (api.catalog.ripper_router) keep their own check, require_ripper_access;
tests/test_ripper_service_token.py covers those.

Uses dependency injection mocking so no real database is required.
"""

import re
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient

from api.catalog import ripper_router, router as catalog_router
from api.episodes import router as episodes_router
from api.extras import router as extras_router
from api.loans import router as loans_router
from api.releases import router as releases_router
from api.storage_locations import router as storage_locations_router
from api.wishlist import router as wishlist_router

# Values that get a path past its own checks where one is a fixed set.
_PATH_VALUES = {"media_type": "movie", "kind": "discs"}


def _get_paths(router) -> list[str]:
    paths = []
    for route in router.routes:
        if isinstance(route, APIRoute) and "GET" in route.methods:
            paths.append(re.sub(r"\{(\w+)(?::\w+)?\}", lambda m: _PATH_VALUES.get(m.group(1), f"{m.group(1)}-1"), route.path))
    return paths


CATALOG_GETS = _get_paths(catalog_router)
# The other catalog-side routers that answered reads without a sign-in.
OTHER_GETS = [
    path
    for router in (releases_router, loans_router, episodes_router, wishlist_router,
                   storage_locations_router, extras_router)
    for path in _get_paths(router)
]
RIPPER_PATHS = {route.path for route in ripper_router.routes}


def _db(row=None):
    """Every query answers ``row`` and no rows; None means no session and no phone token."""
    session = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = row
    result.scalars.return_value.all.return_value = []
    result.scalar.return_value = 0
    result.all.return_value = []
    session.execute = AsyncMock(return_value=result)
    session.scalar = AsyncMock(return_value=0)
    session.add = MagicMock()
    session.commit = AsyncMock()
    return session


@pytest.fixture()
def app():
    from main import app as fastapi_app

    yield fastapi_app
    fastapi_app.dependency_overrides.clear()


def _use_db(app, row=None):
    from db.database import get_db

    db = _db(row)

    async def override():
        yield db

    app.dependency_overrides[get_db] = override
    return db


async def _get(app, path, headers=None, cookies=None):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test", cookies=cookies) as ac:
        return await ac.get(path, headers=headers or {})


def test_the_catalog_router_has_gets_to_check():
    # A rename of the router or its routes must not leave this file checking nothing.
    assert len(CATALOG_GETS) >= 20
    assert "/api/catalog/movies" in CATALOG_GETS
    assert "/api/catalog/discs" in CATALOG_GETS
    assert "/api/catalog/stats" in CATALOG_GETS


def test_ripper_routes_are_the_only_catalog_routes_left_out():
    assert RIPPER_PATHS == {"/api/catalog/discs/search", "/api/catalog/discs", "/api/catalog/discs/{disc_id}",
                            "/api/catalog/link-source"}
    from api.mobile_auth import require_ripper_access

    for route in ripper_router.routes:
        assert any(d.call is require_ripper_access for d in route.dependant.dependencies), route.path


@pytest.mark.asyncio
@pytest.mark.parametrize("path", CATALOG_GETS + OTHER_GETS)
async def test_signed_out_is_401(app, path):
    db = _use_db(app)
    resp = await _get(app, path)
    assert resp.status_code == 401
    db.execute.assert_not_awaited()  # no catalog query ran


@pytest.mark.asyncio
@pytest.mark.parametrize("path", CATALOG_GETS + OTHER_GETS)
async def test_expired_or_unknown_session_is_401(app, path):
    _use_db(app)  # no session row for the cookie
    resp = await _get(app, path, cookies={"session_id": "gone"})
    assert resp.status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize("path", CATALOG_GETS + OTHER_GETS)
async def test_signed_in_gets_past_the_gate(app, path):
    """Signed in as sibling tests do it (the extras previews also take the
    web session they always needed). What each route then answers on real
    data is pinned by its own module's tests, which now sign in too; here the
    mocked database can make a route fail later, so only the gate is checked."""
    from api.auth import require_session
    from api.mobile_auth import require_any_auth

    async def signed_in():
        return MagicMock()

    _use_db(app)
    app.dependency_overrides[require_any_auth] = signed_in
    app.dependency_overrides[require_session] = signed_in
    resp = await _get(app, path)
    assert resp.status_code not in (401, 403), resp.text


@pytest.mark.asyncio
async def test_a_real_web_session_cookie_reads_the_catalog(app):
    from datetime import datetime, timedelta, timezone

    session_row = MagicMock()
    session_row.expires_at = datetime.now(timezone.utc) + timedelta(hours=1)
    db = _use_db(app, row=session_row)
    resp = await _get(app, "/api/catalog/movies", cookies={"session_id": "s1"})
    assert resp.status_code == 200
    assert resp.json() == []
    assert db.execute.await_count >= 2  # the session lookup, then the list


@pytest.mark.asyncio
async def test_a_phone_bearer_token_reads_the_catalog(app):
    phone = MagicMock()
    phone.last_used_at = None
    _use_db(app, row=phone)
    resp = await _get(app, "/api/catalog/discs", headers={"Authorization": "Bearer phone-token"})
    assert resp.status_code == 200
    assert resp.json() == []
