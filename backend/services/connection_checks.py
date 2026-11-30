"""
Checks of what the app depends on outside itself, for Settings > Status (api/system_status.py).

Each check returns one of three states: ``ok``, ``unreachable`` (configured but not answering
or refusing) or ``not_configured``. All checks run at once with short time-outs. Nothing a
check returns or logs carries a key, a token or a URL: errors are plain sentences built here,
never an HTTP library's message (those include the full request URL, query string and all).

The last success and the last error of every check are kept in memory between calls, so the
panel can say "last worked at ..." after a failure. A restart forgets them.
"""

from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional

import httpx

from config.settings import settings
from services import storage_paths
from services.job_status import error_text
from utils.logging import logger

HTTP_TIMEOUT_SECONDS = 4.0
FOLDER_TIMEOUT_SECONDS = 5.0
DB_TIMEOUT_SECONDS = 4.0
# Every check is cut off here, whatever it is waiting on.
CHECK_DEADLINE_SECONDS = 8.0

OMDB_URL = "https://www.omdbapi.com/"
OMDB_PROBE_ID = "tt0111161"
TMDB_URL = "https://api.themoviedb.org/3/configuration"

OK = "ok"
UNREACHABLE = "unreachable"
NOT_CONFIGURED = "not_configured"


@dataclass
class CheckResult:
    status: str
    detail: Optional[str] = None
    error: Optional[str] = None


def http_error_words(exc: BaseException, timeout: float = HTTP_TIMEOUT_SECONDS) -> str:
    """A plain sentence for a failed HTTP call. Never the exception text: it holds the URL."""
    if isinstance(exc, (httpx.TimeoutException, asyncio.TimeoutError)):
        return f"No answer within {timeout:g} seconds."
    if isinstance(exc, httpx.ConnectError):
        return "Could not connect. It may be switched off, or the address is wrong."
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code in (401, 403):
            return f"The key was refused (error {code})."
        return f"It answered with error {code}."
    if isinstance(exc, (httpx.InvalidURL, httpx.UnsupportedProtocol)):
        return "The address set on the server is not a valid web address."
    if isinstance(exc, httpx.HTTPError):
        return "The connection failed part way."
    return f"The check failed ({type(exc).__name__})."


def _elapsed_words(started: float) -> str:
    return f"Answered in {int((time.monotonic() - started) * 1000)} ms"


# ---------------------------------------------------------------------------
# the checks
# ---------------------------------------------------------------------------


async def check_database(session_factory: Optional[Callable[[], Any]] = None) -> CheckResult:
    from sqlalchemy import text

    if session_factory is None:
        from db.database import AsyncSessionLocal as session_factory  # noqa: N811
    started = time.monotonic()

    async def _ping() -> None:
        async with session_factory() as session:
            await session.execute(text("SELECT 1"))

    try:
        await asyncio.wait_for(_ping(), timeout=DB_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        return CheckResult(UNREACHABLE, error=f"No answer within {DB_TIMEOUT_SECONDS:g} seconds.")
    except (OSError, ConnectionError):
        return CheckResult(UNREACHABLE, error="Could not connect to the database.")
    except Exception as exc:  # pylint: disable=broad-except
        return CheckResult(UNREACHABLE, error=f"The database answered with an error: {error_text(exc)}")
    return CheckResult(OK, detail=_elapsed_words(started))


async def check_disc_ripper(client: httpx.AsyncClient) -> CheckResult:
    base = (settings.disc_ripper_url or "").strip().rstrip("/")
    if not base:
        return CheckResult(NOT_CONFIGURED, detail="No disc ripper address is set on the server.")
    started = time.monotonic()
    try:
        response = await client.get(f"{base}/health")
        response.raise_for_status()
    except Exception as exc:  # pylint: disable=broad-except
        return CheckResult(UNREACHABLE, error=http_error_words(exc))
    return CheckResult(OK, detail=_elapsed_words(started))


async def check_omdb(client: httpx.AsyncClient) -> CheckResult:
    key = settings.omdb_api_key
    if not key:
        return CheckResult(NOT_CONFIGURED, detail="No OMDb key is set on the server.")
    try:
        response = await client.get(OMDB_URL, params={"apikey": key, "i": OMDB_PROBE_ID})
        body = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}
    except Exception as exc:  # pylint: disable=broad-except
        return CheckResult(UNREACHABLE, error=http_error_words(exc))
    omdb_error = body.get("Error") if isinstance(body, dict) else None
    if response.status_code >= 400 or (isinstance(body, dict) and body.get("Response") == "False"):
        # OMDb's own sentence ("Invalid API key!", "Request limit reached!") holds no secret.
        words = f"OMDb said: {str(omdb_error)[:120]}" if omdb_error else f"It answered with error {response.status_code}."
        return CheckResult(UNREACHABLE, error=words)
    return CheckResult(OK, detail="Key set; a test lookup worked.")


async def check_tmdb(client: httpx.AsyncClient) -> CheckResult:
    key = settings.tmdb_api_key
    if not key:
        return CheckResult(NOT_CONFIGURED, detail="No TMDB key is set on the server.")
    try:
        response = await client.get(TMDB_URL, params={"api_key": key})
        response.raise_for_status()
    except Exception as exc:  # pylint: disable=broad-except
        return CheckResult(UNREACHABLE, error=http_error_words(exc))
    return CheckResult(OK, detail="Key set; a test lookup worked.")


async def check_vision_model(client: httpx.AsyncClient) -> CheckResult:
    base = (settings.localai_url or "").strip().rstrip("/")
    if not base:
        return CheckResult(NOT_CONFIGURED, detail="No vision model address is set on the server.")
    headers = {"Authorization": f"Bearer {settings.localai_api_key}"} if settings.localai_api_key else {}
    try:
        response = await client.get(f"{base}/v1/models", headers=headers)
        response.raise_for_status()
        body = response.json()
    except Exception as exc:  # pylint: disable=broad-except
        return CheckResult(UNREACHABLE, error=http_error_words(exc))
    model = settings.localai_vision_model
    listed = {
        str(entry.get("id")) for entry in (body.get("data") or []) if isinstance(entry, dict)
    } if isinstance(body, dict) else set()
    if model and listed and model not in listed:
        return CheckResult(OK, detail=f"Reachable, but the model {model} is not in its list.")
    return CheckResult(OK, detail=f"Reachable; model {model}." if model else "Reachable.")


async def check_decision_model(client: httpx.AsyncClient) -> CheckResult:
    from services.ingest_ai_classifier import HOSTED_BASE_URL, is_hosted

    mode = (settings.ingest_ai_mode or "off").strip().lower()
    base = (settings.ingest_ai_base_url or HOSTED_BASE_URL).strip().rstrip("/")
    if is_hosted(base) and not settings.ingest_ai_api_key:
        return CheckResult(NOT_CONFIGURED, detail="No decision model is set up (Inbox AI suggestions are off).")
    headers = {"Authorization": f"Bearer {settings.ingest_ai_api_key}"} if settings.ingest_ai_api_key else {}
    try:
        response = await client.get(base, headers=headers)
    except Exception as exc:  # pylint: disable=broad-except
        return CheckResult(UNREACHABLE, error=http_error_words(exc))
    if response.status_code in (401, 403):
        return CheckResult(UNREACHABLE, error=f"The key was refused (error {response.status_code}).")
    if response.status_code >= 500:
        return CheckResult(UNREACHABLE, error=f"It answered with error {response.status_code}.")
    # Any other answer means the server is there; the address has no health route of its own.
    return CheckResult(OK, detail=f"Reachable; Inbox AI mode is {mode}.")


def folder_problem(path: str) -> Optional[str]:
    """None when the folder exists and can be listed and written to, else what is wrong."""
    if not os.path.isdir(path):
        return "does not exist or is not a folder"
    try:
        with os.scandir(path) as entries:
            next(entries, None)
    except OSError:
        return "cannot be read"
    if not os.access(path, os.W_OK):
        return "cannot be written to"
    return None


async def _folders(paths: List[str], what: str) -> CheckResult:
    paths = [path for path in paths if path]
    if not paths:
        return CheckResult(NOT_CONFIGURED, detail=f"No {what} is set.")
    problems = []
    for path in paths:
        try:
            problem = await asyncio.wait_for(asyncio.to_thread(folder_problem, path), FOLDER_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            problem = f"did not answer within {FOLDER_TIMEOUT_SECONDS:g} seconds (a network share that is down?)"
        if problem:
            problems.append(f"{path} {problem}")
    if problems:
        return CheckResult(UNREACHABLE, detail=", ".join(paths), error="; ".join(problems) + ".")
    return CheckResult(OK, detail=f"{', '.join(paths)}: exists, readable, writable")


async def check_ingest_folders() -> CheckResult:
    return await _folders(list(storage_paths.ingest_roots() or []), "ingest folder")


async def check_library_folder() -> CheckResult:
    return await _folders([storage_paths.library_root()], "library folder")


# ---------------------------------------------------------------------------
# running them
# ---------------------------------------------------------------------------

CHECKS: List[Dict[str, str]] = [
    {"id": "database", "label": "Database"},
    {"id": "disc_ripper", "label": "Disc ripper"},
    {"id": "omdb", "label": "OMDb (metadata)"},
    {"id": "tmdb", "label": "TMDB (metadata)"},
    {"id": "vision_model", "label": "Vision model (cover scan, content check)"},
    {"id": "decision_model", "label": "Decision model (Inbox AI)"},
    {"id": "ingest_folders", "label": "Ingest folder"},
    {"id": "library_folder", "label": "Library"},
]


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value else None


class ConnectionMonitor:
    def __init__(self, clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        self.clock = clock
        self._history: Dict[str, Dict[str, Any]] = {}

    def reset(self) -> None:
        self._history.clear()

    async def run(
        self,
        transport: Optional[httpx.AsyncBaseTransport] = None,
        session_factory: Optional[Callable[[], Any]] = None,
    ) -> Dict[str, Any]:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_SECONDS, transport=transport) as client:
            runners: Dict[str, Callable[[], Awaitable[CheckResult]]] = {
                "database": lambda: check_database(session_factory),
                "disc_ripper": lambda: check_disc_ripper(client),
                "omdb": lambda: check_omdb(client),
                "tmdb": lambda: check_tmdb(client),
                "vision_model": lambda: check_vision_model(client),
                "decision_model": lambda: check_decision_model(client),
                "ingest_folders": check_ingest_folders,
                "library_folder": check_library_folder,
            }

            async def _one(check_id: str) -> CheckResult:
                try:
                    return await asyncio.wait_for(runners[check_id](), CHECK_DEADLINE_SECONDS)
                except asyncio.TimeoutError:
                    return CheckResult(UNREACHABLE, error=f"No answer within {CHECK_DEADLINE_SECONDS:g} seconds.")
                except Exception as exc:  # pylint: disable=broad-except
                    return CheckResult(UNREACHABLE, error=f"The check failed ({type(exc).__name__}).")

            ids = [check["id"] for check in CHECKS]
            results = await asyncio.gather(*(_one(check_id) for check_id in ids))

        now = self.clock()
        out = []
        for check, result in zip(CHECKS, results):
            history = self._history.setdefault(check["id"], {})
            if result.status == OK:
                history["lastOkAt"] = now
            elif result.status == UNREACHABLE:
                history["lastError"] = result.error
                history["lastErrorAt"] = now
                logger.warning("Connection check failed", check=check["id"], error=result.error)
            out.append({
                "id": check["id"],
                "label": check["label"],
                "status": result.status,
                "detail": result.detail,
                "error": result.error,
                "checkedAt": now.isoformat(),
                "lastOkAt": _iso(history.get("lastOkAt")),
                "lastError": history.get("lastError"),
                "lastErrorAt": _iso(history.get("lastErrorAt")),
            })
        return {"checkedAt": now.isoformat(), "connections": out}


monitor = ConnectionMonitor()
