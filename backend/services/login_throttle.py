"""
Sign-in attempt limiting for /api/auth/login and /api/mobile/login.

Two brakes, both in memory (one backend process; a restart clears them):

* Per client address: after ``max_failures`` wrong passphrases within
  ``window_seconds``, that address is refused for ``lockout_seconds``. The
  cool-down is not extended by attempts made during it, so a bad client can
  hold an address out for at most one cool-down at a time, never for good.
  A correct passphrase clears the address's count.
* Global: once ``global_max_failures`` wrong passphrases (from any addresses)
  fall within ``window_seconds``, further attempts are refused until the oldest
  of them ages out of the window. This slows a guesser spread over many
  addresses. An address that has signed in successfully recently ("known
  good") is not held by the global brake, so the owner's own browser or phone
  still gets in during such an attack (its own per-address limit still
  applies).

Every table is bounded: ``max_clients`` tracked addresses and
``max_known_good`` remembered good addresses, oldest dropped first; the
global list never holds more than ``global_max_failures`` timestamps.

The clock is injectable (``clock=``) so tests can move time forward.
"""

from __future__ import annotations

import ipaddress
import math
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from typing import Callable, Iterable

from fastapi import Request


@dataclass
class _ClientState:
    failures: deque = field(default_factory=deque)
    locked_until: float = 0.0


@dataclass(frozen=True)
class Refusal:
    """Why an attempt is refused and how long to wait (whole seconds, >= 1)."""

    retry_after: int
    scope: str  # "client" or "global"

    @property
    def message(self) -> str:
        minutes = max(1, math.ceil(self.retry_after / 60))
        wait = "1 minute" if minutes == 1 else f"{minutes} minutes"
        if self.scope == "global":
            return f"Too many wrong passphrases have been tried. Try again in {wait}."
        return f"Too many wrong passphrases. Try again in {wait}."


class LoginThrottle:
    def __init__(
        self,
        *,
        max_failures: int = 5,
        window_seconds: float = 900,
        lockout_seconds: float = 300,
        global_max_failures: int = 30,
        known_good_seconds: float = 30 * 24 * 3600,
        max_clients: int = 1024,
        max_known_good: int = 256,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.max_failures = max(1, int(max_failures))
        self.window = float(window_seconds)
        self.lockout = float(lockout_seconds)
        self.global_max = max(1, int(global_max_failures))
        self.known_good_seconds = float(known_good_seconds)
        self.max_clients = max(1, int(max_clients))
        self.max_known_good = max(1, int(max_known_good))
        self.clock = clock
        self.reset()

    def reset(self) -> None:
        self._clients: OrderedDict[str, _ClientState] = OrderedDict()
        self._known_good: OrderedDict[str, float] = OrderedDict()
        self._global: deque[float] = deque(maxlen=self.global_max)

    # -- queries ---------------------------------------------------------

    def check(self, client: str) -> Refusal | None:
        """Refusal for an attempt from ``client`` right now, or None to let it through."""
        now = self.clock()
        state = self._clients.get(client)
        if state is not None and state.locked_until > now:
            return Refusal(_ceil(state.locked_until - now), "client")
        if not self._is_known_good(client, now):
            wait = self._global_wait(now)
            if wait > 0:
                return Refusal(_ceil(wait), "global")
        return None

    # -- updates ---------------------------------------------------------

    def record_failure(self, client: str) -> Refusal | None:
        """Count a wrong passphrase. Returns the refusal it triggers, if any."""
        now = self.clock()
        self._global.append(now)
        state = self._clients.get(client)
        if state is None:
            state = _ClientState(failures=deque(maxlen=self.max_failures))
            self._clients[client] = state
        else:
            self._clients.move_to_end(client)
        while state.failures and state.failures[0] <= now - self.window:
            state.failures.popleft()
        state.failures.append(now)
        if len(state.failures) >= self.max_failures:
            state.failures.clear()
            state.locked_until = now + self.lockout
        self._prune(now)
        return self.check(client)

    def record_success(self, client: str) -> None:
        now = self.clock()
        self._clients.pop(client, None)
        self._known_good[client] = now
        self._known_good.move_to_end(client)
        while len(self._known_good) > self.max_known_good:
            self._known_good.popitem(last=False)

    # -- internals -------------------------------------------------------

    def _is_known_good(self, client: str, now: float) -> bool:
        seen = self._known_good.get(client)
        if seen is None:
            return False
        if now - seen > self.known_good_seconds:
            del self._known_good[client]
            return False
        return True

    def _global_wait(self, now: float) -> float:
        while self._global and self._global[0] <= now - self.window:
            self._global.popleft()
        if len(self._global) < self.global_max:
            return 0.0
        return self._global[0] + self.window - now

    def _prune(self, now: float) -> None:
        if len(self._clients) <= self.max_clients:
            return
        # Drop addresses that hold nothing any more, then the least recently
        # seen ones that are not locked, and only then locked ones.
        for key in [k for k, s in self._clients.items() if not self._active(s, now)]:
            del self._clients[key]
        if len(self._clients) <= self.max_clients:
            return
        for key in [k for k, s in self._clients.items() if s.locked_until <= now]:
            if len(self._clients) <= self.max_clients:
                return
            del self._clients[key]
        while len(self._clients) > self.max_clients:
            self._clients.popitem(last=False)

    def _active(self, state: _ClientState, now: float) -> bool:
        if state.locked_until > now:
            return True
        return any(t > now - self.window for t in state.failures)

    # For tests and diagnostics.
    @property
    def tracked_clients(self) -> int:
        return len(self._clients)

    @property
    def known_good_clients(self) -> int:
        return len(self._known_good)


def _ceil(seconds: float) -> int:
    return max(1, math.ceil(seconds))


# ---------------------------------------------------------------------------
# Which address an attempt comes from
# ---------------------------------------------------------------------------

def parse_networks(entries: Iterable[str]) -> list:
    networks = []
    for entry in entries or []:
        try:
            networks.append(ipaddress.ip_network(str(entry).strip(), strict=False))
        except ValueError:
            continue
    return networks


def client_address(request: Request, trusted_proxies: list) -> str:
    """The address an attempt is counted against.

    The connecting peer, unless that peer is a configured trusted proxy and
    sent X-Forwarded-For: then the right-most forwarded entry (the address that
    proxy saw). Any forwarded value from an untrusted peer is ignored, since
    the backend port is reachable directly.
    """
    peer = request.client.host if request.client else ""
    if trusted_proxies and peer:
        try:
            peer_ip = ipaddress.ip_address(peer)
        except ValueError:
            peer_ip = None
        if peer_ip is not None and any(peer_ip in net for net in trusted_proxies):
            forwarded = request.headers.get("x-forwarded-for") or ""
            last = forwarded.split(",")[-1].strip()
            if last:
                try:
                    return str(ipaddress.ip_address(last))
                except ValueError:
                    pass
    return peer or "unknown"
