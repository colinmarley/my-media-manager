"""RIPPER_SERVICE_TOKEN: the shared secret disc-ripper-service presents on the
routes it calls (api/mobile_auth.require_ripper_access), and that this backend
sends when it calls the ripper (api/ripper_proxy.py).

Requests are chosen so a caller that gets past the auth check gets a known
answer without a database (an empty search, a 400 or 422 from the route's own
checks): anything but 401 means the credential was accepted.
"""

from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

from api import mobile_auth, ripper_proxy
from config.settings import settings

TOKEN = "test-ripper-token-0123456789abcdef"
SERVICE = {"Authorization": f"Bearer {TOKEN}"}

# (method, path, json body, status once past the auth check)
RIPPER_ROUTES = [
    ("GET", "/api/catalog/discs/search", None, 200),
    ("GET", "/api/catalog/discs/disc-1", None, 404),
    ("POST", "/api/catalog/discs", [], 422),
    ("POST", "/api/catalog/link-source", {}, 400),
    ("PUT", "/api/rips/job-1", {}, 422),
]
# Routes that need a sign-in whatever the token setting; the token must not open them.
PROTECTED_ROUTES = [
    ("PUT", "/api/catalog/discs/disc-1", {"title": "X"}),
    ("DELETE", "/api/catalog/discs/disc-1", None),
    ("GET", "/api/catalog/discs", None),
    ("GET", "/api/catalog/discs/disc-1/files", None),
    ("POST", "/api/catalog/tapes", []),
    ("GET", "/api/rips", None),
    ("GET", "/api/auth/me", None),
    ("GET", "/api/ripper/jobs", None),
]


def _db(row=None):
    """Every query answers ``row`` (None: no session, no phone token, no disc)."""
    session = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = row
    result.scalars.return_value.all.return_value = []
    session.execute = AsyncMock(return_value=result)
    session.commit = AsyncMock()
    return session


@pytest.fixture()
def app():
    from main import app as fastapi_app

    yield fastapi_app
    fastapi_app.dependency_overrides.clear()


@pytest.fixture()
def token_set(monkeypatch):
    monkeypatch.setattr(settings, "ripper_service_token", TOKEN)


@pytest.fixture()
def token_unset(monkeypatch):
    monkeypatch.setattr(settings, "ripper_service_token", "")


def _use_db(app, row=None):
    from db.database import get_db

    db = _db(row)

    async def override():
        yield db

    app.dependency_overrides[get_db] = override
    return db


async def _call(app, method, path, body=None, headers=None, cookies=None):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test", cookies=cookies) as ac:
        return await ac.request(method, path, json=body, headers=headers or {})


@pytest.mark.usefixtures("token_set")
class TestTokenSet:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("method,path,body,ok", RIPPER_ROUTES)
    async def test_no_credential_is_401(self, app, method, path, body, ok):
        _use_db(app)
        resp = await _call(app, method, path, body)
        assert resp.status_code == 401

    @pytest.mark.asyncio
    @pytest.mark.parametrize("method,path,body,ok", RIPPER_ROUTES)
    @pytest.mark.parametrize("header", [
        f"Bearer {TOKEN}x",
        f"Bearer {TOKEN[:-1]}",
        "Bearer wrong",
        "Bearer ",
        "Bearer",
        f"Basic {TOKEN}",
        "Bearer \xe9t\xe9".encode("latin-1"),  # not ASCII: still a 401, not a 500
    ])
    async def test_wrong_credential_is_401(self, app, method, path, body, ok, header):
        _use_db(app)
        resp = await _call(app, method, path, body, headers={"Authorization": header})
        assert resp.status_code == 401

    @pytest.mark.asyncio
    @pytest.mark.parametrize("method,path,body,ok", RIPPER_ROUTES)
    async def test_service_token_is_accepted(self, app, method, path, body, ok):
        db = _use_db(app)
        resp = await _call(app, method, path, body, headers=SERVICE)
        assert resp.status_code == ok
        if path == "/api/catalog/discs/search":
            assert resp.json() == []
            # No phone-token lookup for the service token.
            db.execute.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_lowercase_scheme_is_accepted(self, app):
        _use_db(app)
        resp = await _call(app, "GET", "/api/catalog/discs/search", headers={"Authorization": f"bearer {TOKEN}"})
        assert resp.status_code == 200

    @pytest.mark.asyncio
    @pytest.mark.parametrize("path,body,ok", [
        ("/api/catalog/discs/search", None, 200),
        ("/api/catalog/link-source", {}, 400),
    ])
    async def test_web_session_is_accepted(self, app, path, body, ok):
        _use_db(app, row=MagicMock())  # the session row
        method = "GET" if body is None else "POST"
        resp = await _call(app, method, path, body, cookies={"session_id": "s1"})
        assert resp.status_code == ok

    @pytest.mark.asyncio
    async def test_phone_bearer_token_still_works(self, app):
        phone = MagicMock()
        phone.last_used_at = None
        db = _use_db(app, row=phone)
        resp = await _call(app, "POST", "/api/catalog/link-source", {}, headers={"Authorization": "Bearer phone-token"})
        assert resp.status_code == 400
        db.execute.assert_awaited()  # looked up as a phone token

    @pytest.mark.asyncio
    @pytest.mark.parametrize("method,path,body", PROTECTED_ROUTES)
    async def test_token_opens_no_other_route(self, app, method, path, body):
        _use_db(app)  # the service token is not a phone token: no row
        resp = await _call(app, method, path, body, headers=SERVICE)
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_service_token_is_not_a_phone_token(self, app):
        _use_db(app)
        resp = await _call(app, "GET", "/api/mobile/me", headers=SERVICE)
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_tape_create_needs_a_sign_in_not_the_token(self, app):
        _use_db(app)
        assert (await _call(app, "POST", "/api/catalog/tapes", [])).status_code == 401
        assert (await _call(app, "POST", "/api/catalog/tapes", [], headers=SERVICE)).status_code == 401
        _use_db(app, row=MagicMock())
        signed_in = await _call(app, "POST", "/api/catalog/tapes", [], cookies={"session_id": "s1"})
        assert signed_in.status_code == 422

    @pytest.mark.asyncio
    async def test_failed_attempts_do_not_count_as_sign_in_failures(self, app):
        from api.auth import get_login_throttle

        _use_db(app)
        for _ in range(30):
            await _call(app, "GET", "/api/catalog/discs/search", headers={"Authorization": "Bearer wrong"})
        assert get_login_throttle().check("127.0.0.1") is None
        resp = await _call(app, "GET", "/api/catalog/discs/search", headers=SERVICE)
        assert resp.status_code == 200

    def test_no_startup_warning(self, monkeypatch):
        log = MagicMock()
        monkeypatch.setattr(mobile_auth, "logger", log)
        assert mobile_auth.warn_if_ripper_routes_open() is False
        log.warning.assert_not_called()


@pytest.mark.usefixtures("token_unset")
class TestTokenUnset:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("method,path,body,ok", RIPPER_ROUTES)
    async def test_routes_stay_open(self, app, method, path, body, ok):
        _use_db(app)
        resp = await _call(app, method, path, body)
        assert resp.status_code == ok

    @pytest.mark.asyncio
    async def test_tape_create_needs_a_sign_in(self, app):
        _use_db(app)
        assert (await _call(app, "POST", "/api/catalog/tapes", [])).status_code == 401
        _use_db(app, row=MagicMock())
        signed_in = await _call(app, "POST", "/api/catalog/tapes", [], cookies={"session_id": "s1"})
        assert signed_in.status_code == 422

    @pytest.mark.asyncio
    async def test_any_bearer_is_ignored_on_open_routes(self, app):
        _use_db(app)
        resp = await _call(app, "GET", "/api/catalog/discs/search", headers={"Authorization": "Bearer whatever"})
        assert resp.status_code == 200

    @pytest.mark.asyncio
    @pytest.mark.parametrize("method,path,body", PROTECTED_ROUTES)
    async def test_protected_routes_unchanged(self, app, method, path, body):
        _use_db(app)
        resp = await _call(app, method, path, body, headers=SERVICE)
        assert resp.status_code == 401

    def test_whitespace_counts_as_unset(self, monkeypatch):
        monkeypatch.setattr(settings, "ripper_service_token", "   ")
        assert mobile_auth.ripper_service_token() == ""
        assert mobile_auth.is_ripper_service_token("   ") is False

    def test_one_startup_warning_without_the_token(self, monkeypatch):
        log = MagicMock()
        monkeypatch.setattr(mobile_auth, "logger", log)
        assert mobile_auth.warn_if_ripper_routes_open() is True
        log.warning.assert_called_once()
        assert "RIPPER_SERVICE_TOKEN" in log.warning.call_args.args[0]


@pytest.mark.parametrize("name", ["RIPPER_SERVICE_TOKEN", "MEDIA_LIBRARY_RIPPER_SERVICE_TOKEN"])
def test_settings_read_the_env_var(monkeypatch, name):
    from config.settings import LibrarySettings

    monkeypatch.delenv("RIPPER_SERVICE_TOKEN", raising=False)
    monkeypatch.delenv("MEDIA_LIBRARY_RIPPER_SERVICE_TOKEN", raising=False)
    monkeypatch.setenv(name, TOKEN)
    assert LibrarySettings(_env_file=None).ripper_service_token == TOKEN


def test_settings_default_is_empty(monkeypatch):
    from config.settings import LibrarySettings

    monkeypatch.delenv("RIPPER_SERVICE_TOKEN", raising=False)
    monkeypatch.delenv("MEDIA_LIBRARY_RIPPER_SERVICE_TOKEN", raising=False)
    assert LibrarySettings(_env_file=None).ripper_service_token == ""


def test_settings_repr_hides_the_token(monkeypatch):
    monkeypatch.setattr(settings, "ripper_service_token", TOKEN)
    assert TOKEN not in repr(settings)


class _CapturingClient:
    headers: dict | None = None

    def __init__(self, *args, headers=None, **kwargs):
        _CapturingClient.headers = dict(headers or {})

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url):
        resp = MagicMock()
        resp.raise_for_status = MagicMock()
        resp.json.return_value = []
        return resp


class TestRipperProxySendsToken:
    @pytest.fixture(autouse=True)
    def _client(self, app, monkeypatch):
        from api.mobile_auth import require_any_auth

        async def signed_in():
            return MagicMock()

        app.dependency_overrides[require_any_auth] = signed_in
        _CapturingClient.headers = None
        monkeypatch.setattr(ripper_proxy.httpx, "AsyncClient", _CapturingClient)

    @pytest.mark.asyncio
    async def test_sends_the_token_when_set(self, app, monkeypatch):
        monkeypatch.setattr(settings, "ripper_service_token", TOKEN)
        resp = await _call(app, "GET", "/api/ripper/jobs")
        assert resp.status_code == 200
        assert _CapturingClient.headers == {"Authorization": f"Bearer {TOKEN}"}
        assert TOKEN not in resp.text

    @pytest.mark.asyncio
    async def test_sends_no_authorization_when_unset(self, app, monkeypatch):
        monkeypatch.setattr(settings, "ripper_service_token", "")
        resp = await _call(app, "GET", "/api/ripper/jobs")
        assert resp.status_code == 200
        assert _CapturingClient.headers == {}
