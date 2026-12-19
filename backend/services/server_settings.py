"""
Server settings that can be changed from Settings > Server (api/server_settings.py).

Each one is a field of ``config.settings`` that used to be environment-only. A value saved here
is stored in ``app_config`` under ``server_settings`` (a JSON object, attribute -> value; no
migration) and put on ``settings`` at once and again at every startup, before the background
jobs start, the same way the tape ingest settings are (api/tape_settings.py). "Reset to default"
removes the saved value and puts back what the server started with (environment variable, else
the code default).

When a change is used:

* retention windows: read by every retention pass, so the next pass uses them;
* library check interval and "file is gone" check interval: the loops read them after each
  run, so the wait after the next run uses them (a timer that was off at startup needs a
  restart to start);
* hold ripped extras: read for every file the Inbox files, so at once;
* session length: read when someone signs in, so new sign-ins get it (sessions that already
  exist keep their end time).

Keys, the passphrase, the database URL and service tokens are not here and never will be: they
stay environment-only and no route returns them (only whether they are set).
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from config.settings import settings
from utils.logging import logger

CONFIG_KEY = "server_settings"

DAY = "days"


@dataclass(frozen=True)
class ServerSetting:
    key: str  # the attribute on config.settings
    label: str
    group: str
    description: str
    kind: str  # "int" | "bool"
    applies: str
    unit: Optional[str] = None
    minimum: Optional[int] = None
    maximum: Optional[int] = None
    zero_allowed: bool = False  # 0 is allowed below ``minimum`` (it means "off" / "never")
    zero_means: Optional[str] = None


_RETENTION_APPLIES = "From the next clean-up run."
_MAX_DAYS = 3650

SERVER_SETTINGS: List[ServerSetting] = [
    ServerSetting(
        "retention_ingress_history_days", "Inbox processing history", "Clean-up (retention)",
        "How long the record of what the Inbox did with each file is kept.",
        "int", _RETENTION_APPLIES, DAY, 1, _MAX_DAYS,
    ),
    ServerSetting(
        "retention_completed_queue_days", "Filed Inbox items", "Clean-up (retention)",
        "How long Inbox items that were filed into the library are kept. Items whose move can still be undone are always kept.",
        "int", _RETENTION_APPLIES, DAY, 1, _MAX_DAYS,
    ),
    ServerSetting(
        "retention_ignored_queue_days", "Ignored Inbox items", "Clean-up (retention)",
        "How long Inbox items you ignored are kept once their file has left the ingest folder.",
        "int", _RETENTION_APPLIES, DAY, 1, _MAX_DAYS, zero_allowed=True, zero_means="never deleted",
    ),
    ServerSetting(
        "retention_dismissed_queue_days", "Dismissed Inbox items", "Clean-up (retention)",
        "How long dismissed Inbox items are kept once their file has left the ingest folder.",
        "int", _RETENTION_APPLIES, DAY, 1, _MAX_DAYS, zero_allowed=True, zero_means="never deleted",
    ),
    ServerSetting(
        "retention_gone_queue_days", "Inbox items whose file is gone", "Clean-up (retention)",
        "How long Inbox items closed because their file disappeared are kept.",
        "int", _RETENTION_APPLIES, DAY, 1, _MAX_DAYS, zero_allowed=True, zero_means="never deleted",
    ),
    ServerSetting(
        "retention_deleted_records_days", "Deleted records", "Clean-up (retention)",
        "How long deleted titles, discs and tapes stay in Activity > Deleted, where they can be put back.",
        "int", _RETENTION_APPLIES, DAY, 1, _MAX_DAYS, zero_allowed=True, zero_means="kept for good",
    ),
    ServerSetting(
        "inventory_interval_minutes", "Library check interval", "Background checks",
        "How often the library folders are walked for new, moved and missing files.",
        "int", "After the next library check.", "minutes", 15, 10080,
    ),
    ServerSetting(
        "ingress_missing_sweep_interval_seconds", "\"File is gone\" check interval", "Background checks",
        "How often open Inbox items are checked against the ingest folder, so items whose file was moved or deleted by hand are closed.",
        "int", "After the next check.", "seconds", 60, 86400, zero_allowed=True, zero_means="only once at startup",
    ),
    ServerSetting(
        "ingress_hold_rip_extras", "Hold ripped extras for review", "Inbox",
        "A ripped extra waits in the rip review (frames and a type picker) instead of going straight to the library.",
        "bool", "At once.",
    ),
    ServerSetting(
        "ingress_hold_rip_episodes", "Hold ripped episodes for review", "Inbox",
        "A TV disc's ripped episode waits in the rip review until its episode is confirmed, instead of going straight to the library.",
        "bool", "At once.",
    ),
    ServerSetting(
        "session_length_hours", "Session length", "Sign-in",
        "How long a web sign-in lasts before the passphrase is asked for again.",
        "int", "For new sign-ins (people already signed in keep their current end time).", "hours", 1, 8760,
    ),
]

# The UI name above differs from the attribute for the session length; map it.
_ATTRIBUTE = {"session_length_hours": "session_expiry_hours"}
BY_KEY: Dict[str, ServerSetting] = {s.key: s for s in SERVER_SETTINGS}
_CLOSED_QUEUE_KEYS = {
    "retention_ignored_queue_days", "retention_dismissed_queue_days", "retention_gone_queue_days",
}

_lock = threading.Lock()
_defaults: Dict[str, Any] = {}  # attribute -> the value the server started with
_saved: Dict[str, Any] = {}  # key -> value saved from Settings (also on ``settings``)
_startup_sweep_interval: Optional[int] = None


def attribute(key: str) -> str:
    return _ATTRIBUTE.get(key, key)


def env_var(key: str) -> str:
    return f"MEDIA_LIBRARY_{attribute(key).upper()}"


def server_default(key: str) -> Any:
    attr = attribute(key)
    with _lock:
        if attr in _defaults:
            return _defaults[attr]
    return getattr(settings, attr)


def current(key: str) -> Any:
    return getattr(settings, attribute(key))


def saved() -> Dict[str, Any]:
    with _lock:
        return dict(_saved)


class InvalidSetting(ValueError):
    """A value the server will not take; the message is shown to the person."""


def validate(key: str, value: Any) -> Any:
    """The value as stored, or InvalidSetting with a sentence."""
    spec = BY_KEY.get(key)
    if spec is None:
        raise InvalidSetting(f"There is no server setting called {key}.")
    if spec.kind == "bool":
        if not isinstance(value, bool):
            raise InvalidSetting(f"{spec.label} must be on or off.")
        return value
    if isinstance(value, bool) or not isinstance(value, int):
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        else:
            raise InvalidSetting(f"{spec.label} must be a whole number.")
    if spec.zero_allowed and value == 0:
        return 0
    if value < (spec.minimum or 0) or (spec.maximum is not None and value > spec.maximum):
        zero = f", or 0 ({spec.zero_means})" if spec.zero_allowed else ""
        raise InvalidSetting(f"{spec.label} must be between {spec.minimum} and {spec.maximum} {spec.unit}{zero}.")
    return value


def _put(key: str, value: Any) -> None:
    attr = attribute(key)
    with _lock:
        _defaults.setdefault(attr, getattr(settings, attr))
        _saved[key] = value
    setattr(settings, attr, value)


def _reset(key: str) -> None:
    attr = attribute(key)
    with _lock:
        _saved.pop(key, None)
        default = _defaults.get(attr, getattr(settings, attr))
    setattr(settings, attr, default)


def apply(values: Dict[str, Any]) -> Dict[str, Any]:
    """Put stored values on ``settings``; skips (and logs) any that are no longer valid."""
    applied: Dict[str, Any] = {}
    for key, value in (values or {}).items():
        try:
            clean = validate(key, value)
        except InvalidSetting as exc:
            logger.warning("Ignoring a saved server setting", setting=key, reason=str(exc))
            continue
        _put(key, clean)
        applied[key] = clean
    return applied


def reset_for_tests() -> None:
    """Put every changed setting back and forget what was saved (tests only)."""
    global _startup_sweep_interval  # pylint: disable=global-statement
    with _lock:
        defaults = dict(_defaults)
        _defaults.clear()
        _saved.clear()
        _startup_sweep_interval = None
    for attr, value in defaults.items():
        setattr(settings, attr, value)


def note_sweep_started(interval: int) -> None:
    """main.py: the "file is gone" loop's interval at startup (0: it ran once and stopped)."""
    global _startup_sweep_interval  # pylint: disable=global-statement
    _startup_sweep_interval = interval


def restart_needed(key: str) -> bool:
    """True when the running server cannot pick the current value up until it restarts."""
    if key == "ingress_missing_sweep_interval_seconds":
        return _startup_sweep_interval == 0 and int(current(key) or 0) > 0
    return False


def unavailable_note(key: str) -> Optional[str]:
    """Why the setting does nothing on this server right now, if it does nothing."""
    if key.startswith("retention_") and not settings.retention_enabled:
        return "The clean-up job is off on the server (MEDIA_LIBRARY_RETENTION_ENABLED)."
    if key in _CLOSED_QUEUE_KEYS and not settings.retention_closed_queue_enabled:
        return (
            "These items are only counted, not deleted, while closed-item clean-up is off on the "
            "server (MEDIA_LIBRARY_RETENTION_CLOSED_QUEUE_ENABLED)."
        )
    if key == "inventory_interval_minutes" and not settings.inventory_enabled:
        return "The library check schedule is off on the server (MEDIA_LIBRARY_INVENTORY_ENABLED)."
    return None


# ---------------------------------------------------------------------------
# app_config
# ---------------------------------------------------------------------------


async def load(db: Any) -> Dict[str, Any]:
    from sqlalchemy import select  # pylint: disable=import-outside-toplevel
    from db.models import AppConfig  # pylint: disable=import-outside-toplevel

    row = (await db.execute(select(AppConfig).where(AppConfig.key == CONFIG_KEY))).scalar_one_or_none()
    if row is None:
        return {}
    try:
        data = json.loads(row.value)
    except (TypeError, ValueError):
        logger.warning("Ignoring stored server settings that are not JSON")
        return {}
    return data if isinstance(data, dict) else {}


async def _store(db: Any, data: Dict[str, Any]) -> None:
    from sqlalchemy import select  # pylint: disable=import-outside-toplevel
    from db.models import AppConfig  # pylint: disable=import-outside-toplevel

    row = (await db.execute(select(AppConfig).where(AppConfig.key == CONFIG_KEY))).scalar_one_or_none()
    serialized = json.dumps(data)
    if row is not None:
        row.value = serialized
    else:
        db.add(AppConfig(key=CONFIG_KEY, value=serialized))
    await db.commit()


async def apply_saved(db: Any) -> Dict[str, Any]:
    """At startup: the values saved from Settings, onto ``settings``."""
    return apply(await load(db))


async def save(db: Any, changes: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate every change first (nothing is saved if one is wrong), then store and apply them.
    A value of None resets that setting to the server default.
    """
    cleaned: Dict[str, Any] = {}
    for key, value in changes.items():
        if key not in BY_KEY:
            raise InvalidSetting(f"There is no server setting called {key}.")
        cleaned[key] = None if value is None else validate(key, value)
    stored = {k: v for k, v in (await load(db)).items() if k in BY_KEY}
    for key, value in cleaned.items():
        if value is None:
            stored.pop(key, None)
        else:
            stored[key] = value
    await _store(db, stored)
    for key, value in cleaned.items():
        if value is None:
            _reset(key)
        else:
            _put(key, value)
    return stored
