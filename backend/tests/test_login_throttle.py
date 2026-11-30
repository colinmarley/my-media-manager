"""
Sign-in attempt limits (services/login_throttle.py) and how both sign-in
routes use them, the session cookie flags, and which address is counted.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import bcrypt
import pytest
from httpx import ASGITransport, AsyncClient

from services.login_throttle import LoginThrottle, client_address, parse_networks


class FakeClock:
    def __init__(self, start: float = 1000.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _throttle(clock, **overrides):
    opts = dict(max_failures=3, window_seconds=600, lockout_seconds=300, global_max_failures=10, clock=clock)
    opts.update(overrides)
    return LoginThrottle(**opts)


# ---------------------------------------------------------------------------
# The throttle itself
# ---------------------------------------------------------------------------

def test_an_address_is_refused_after_n_failures_with_how_long_to_wait():
    clock = FakeClock()
    t = _throttle(clock)
    assert t.record_failure("10.0.0.5") is None
    assert t.record_failure("10.0.0.5") is None
    refusal = t.record_failure("10.0.0.5")
    assert refusal is not None and refusal.scope == "client"
    assert refusal.retry_after == 300
    assert refusal.message == "Too many wrong passphrases. Try again in 5 minutes."
    clock.advance(250)
    again = t.check("10.0.0.5")
    assert again.retry_after == 50
    assert again.message == "Too many wrong passphrases. Try again in 1 minute."
    # Another address is not affected.
    assert t.check("10.0.0.6") is None


def test_the_cool_down_ends_and_attempts_made_during_it_do_not_extend_it():
    clock = FakeClock()
    t = _throttle(clock)
    for _ in range(3):
        t.record_failure("a")
    for _ in range(20):
        clock.advance(10)
        assert t.check("a") is not None  # refused; nothing is recorded
    clock.advance(101)
    assert t.check("a") is None
    # A fresh count starts after the cool-down.
    assert t.record_failure("a") is None


def test_failures_older_than_the_window_do_not_count():
    clock = FakeClock()
    t = _throttle(clock)
    t.record_failure("a")
    t.record_failure("a")
    clock.advance(601)
    assert t.record_failure("a") is None
    assert t.check("a") is None


def test_a_success_clears_the_count_for_that_address():
    clock = FakeClock()
    t = _throttle(clock)
    t.record_failure("a")
    t.record_failure("a")
    t.record_success("a")
    assert t.record_failure("a") is None
    assert t.record_failure("a") is None
    assert t.record_failure("a") is not None


def test_the_global_brake_holds_new_addresses_but_not_one_that_signed_in_recently():
    clock = FakeClock()
    t = _throttle(clock, global_max_failures=5)
    t.record_success("owner")
    for i in range(5):
        t.record_failure(f"guesser-{i}")
    refusal = t.check("guesser-new")
    assert refusal is not None and refusal.scope == "global"
    assert refusal.retry_after == 600
    assert "have been tried" in refusal.message
    assert t.check("owner") is None
    # The brake lifts as the oldest failures leave the window.
    clock.advance(601)
    assert t.check("guesser-new") is None


def test_the_global_brake_is_a_sliding_window_not_a_permanent_block():
    clock = FakeClock()
    t = _throttle(clock, global_max_failures=3, max_failures=100)
    t.record_failure("x")
    clock.advance(100)
    t.record_failure("y")
    clock.advance(100)
    t.record_failure("z")
    assert t.check("new").retry_after == 400  # oldest failure leaves at +600
    clock.advance(401)
    assert t.check("new") is None


def test_a_known_good_address_is_forgotten_after_its_time():
    clock = FakeClock()
    t = _throttle(clock, global_max_failures=2, known_good_seconds=60)
    t.record_success("owner")
    clock.advance(61)
    t.record_failure("g1")
    t.record_failure("g2")
    assert t.check("owner") is not None


def test_state_is_bounded():
    clock = FakeClock()
    t = _throttle(clock, max_clients=50, max_known_good=10, global_max_failures=1000, max_failures=100)
    for i in range(5000):
        t.record_failure(f"10.1.{i // 256}.{i % 256}")
        clock.advance(0.01)
    assert t.tracked_clients <= 50
    assert len(t._global) <= 1000
    for i in range(100):
        t.record_success(f"good-{i}")
    assert t.known_good_clients <= 10


def test_pruning_keeps_locked_addresses_before_unlocked_ones():
    clock = FakeClock()
    t = _throttle(clock, max_clients=3, global_max_failures=1000)
    for _ in range(3):
        t.record_failure("locked")
    for name in ("b", "c", "d", "e"):
        t.record_failure(name)
    assert t.tracked_clients == 3
    assert t.check("locked") is not None


# ---------------------------------------------------------------------------
# Which address is counted
# ---------------------------------------------------------------------------

def _request(peer, forwarded=None):
    headers = {"x-forwarded-for": forwarded} if forwarded else {}
    return SimpleNamespace(client=SimpleNamespace(host=peer), headers=headers)


def test_the_connecting_address_is_used_and_a_forwarded_header_ignored_by_default():
    assert client_address(_request("172.18.0.4", "192.0.2.9"), []) == "172.18.0.4"


def test_a_forwarded_header_from_a_trusted_proxy_names_the_client():
    trusted = parse_networks(["172.18.0.0/16", "not-an-address"])
    assert client_address(_request("172.18.0.4", "198.51.100.1, 192.0.2.9"), trusted) == "192.0.2.9"
    # The same header from anyone else is ignored.
    assert client_address(_request("192.0.2.50", "192.0.2.9"), trusted) == "192.0.2.50"
    # A garbage value falls back to the proxy's own address.
    assert client_address(_request("172.18.0.4", "nonsense"), trusted) == "172.18.0.4"


# ---------------------------------------------------------------------------
# Both sign-in routes
# ---------------------------------------------------------------------------

def _hash(plaintext: str) -> str:
    return bcrypt.hashpw(plaintext.encode(), bcrypt.gensalt(rounds=4)).decode()


def _db_with_hash(hashed: str):
    session = AsyncMock()
    cfg = MagicMock()
    cfg.value = hashed
    result = MagicMock()
    result.scalar_one_or_none.return_value = cfg
    session.execute = AsyncMock(return_value=result)
    session.add = MagicMock()
    session.commit = AsyncMock()
    return session


@pytest.fixture()
def routes():
    """App wired to a mock DB holding the passphrase 'right-one' and a fresh
    throttle on a fake clock."""
    from api.auth import get_login_throttle
    from db.database import get_db
    from main import app

    clock = FakeClock()
    throttle = _throttle(clock)
    db = _db_with_hash(_hash("right-one"))

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_login_throttle] = lambda: throttle
    try:
        yield SimpleNamespace(app=app, clock=clock, throttle=throttle, db=db)
    finally:
        app.dependency_overrides.clear()


LOGIN_ROUTES = ["/api/auth/login", "/api/mobile/login"]


@pytest.mark.parametrize("path", LOGIN_ROUTES)
async def test_route_refuses_after_n_wrong_passphrases_and_says_how_long(routes, path):
    async with AsyncClient(transport=ASGITransport(app=routes.app), base_url="http://test") as ac:
        for _ in range(2):
            assert (await ac.post(path, json={"password": "nope"})).status_code == 401
        third = await ac.post(path, json={"password": "nope"})
        assert third.status_code == 429
        assert third.json()["detail"] == "Too many wrong passphrases. Try again in 5 minutes."
        assert third.headers["retry-after"] == "300"
        # Even the right passphrase waits out the cool-down, without a DB read.
        routes.db.execute.reset_mock()
        locked = await ac.post(path, json={"password": "right-one"})
        assert locked.status_code == 429
        routes.db.execute.assert_not_awaited()
        routes.clock.advance(301)
        assert (await ac.post(path, json={"password": "right-one"})).status_code == 200


@pytest.mark.parametrize("path", LOGIN_ROUTES)
async def test_route_success_resets_the_count(routes, path):
    async with AsyncClient(transport=ASGITransport(app=routes.app), base_url="http://test") as ac:
        for _ in range(2):
            await ac.post(path, json={"password": "nope"})
        assert (await ac.post(path, json={"password": "right-one"})).status_code == 200
        for _ in range(2):
            assert (await ac.post(path, json={"password": "nope"})).status_code == 401


async def test_both_routes_share_one_count_per_address(routes):
    async with AsyncClient(transport=ASGITransport(app=routes.app), base_url="http://test") as ac:
        await ac.post("/api/auth/login", json={"password": "nope"})
        await ac.post("/api/mobile/login", json={"password": "nope"})
        resp = await ac.post("/api/auth/login", json={"password": "nope"})
    assert resp.status_code == 429


async def test_route_global_brake(routes):
    from main import app

    for i in range(10):
        routes.throttle.record_failure(f"203.0.113.{i}")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        resp = await ac.post("/api/mobile/login", json={"password": "right-one"})
    assert resp.status_code == 429
    assert resp.json()["detail"] == "Too many wrong passphrases have been tried. Try again in 10 minutes."


async def test_mobile_login_shape_is_unchanged(routes):
    async with AsyncClient(transport=ASGITransport(app=routes.app), base_url="http://test") as ac:
        resp = await ac.post("/api/mobile/login", json={"password": "right-one", "deviceName": "Pixel"})
    assert resp.status_code == 200
    assert set(resp.json()) == {"token", "expiresAt"}


# ---------------------------------------------------------------------------
# Session cookie flags
# ---------------------------------------------------------------------------

def _cookie_header(resp) -> str:
    return "; ".join(v for k, v in resp.headers.multi_items() if k == "set-cookie")


async def test_cookie_is_httponly_lax_and_not_secure_by_default(routes):
    async with AsyncClient(transport=ASGITransport(app=routes.app), base_url="http://test") as ac:
        resp = await ac.post("/api/auth/login", json={"password": "right-one"})
    header = _cookie_header(resp).lower()
    assert resp.status_code == 200
    assert "session_id=" in header
    assert "httponly" in header
    assert "samesite=lax" in header
    assert "secure" not in header.replace("samesite", "")


async def test_cookie_is_secure_when_the_setting_is_on(routes, monkeypatch):
    from config.settings import settings

    monkeypatch.setattr(settings, "session_cookie_secure", True)
    async with AsyncClient(transport=ASGITransport(app=routes.app), base_url="http://test") as ac:
        resp = await ac.post("/api/auth/login", json={"password": "right-one"})
        header = _cookie_header(resp).lower()
        assert "; secure" in header
        assert "httponly" in header
        assert "samesite=lax" in header
        out = await ac.post("/api/auth/logout", cookies={"session_id": "x"})
    assert "; secure" in _cookie_header(out).lower()


def test_no_unused_session_secret_setting():
    from config.settings import settings

    assert not hasattr(settings, "session_secret_key")
