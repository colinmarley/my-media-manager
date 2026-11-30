"""
What the background jobs did last: started, finished, result, a short summary and the last error.

The jobs are the asyncio tasks main.py starts (the Inbox auto-processor, the missing-file
clean-up, retention, content checks, the startup match refresh). Each one reports here as it
runs; ``GET /api/system/jobs`` (api/system_status.py) reads it for Settings.

Kept in memory only: a restart forgets the history (persisting it would need a table and a
migration, or a write to app_config on every pass of a loop that runs every two seconds).
The library check and the episode fetch keep their own status already; the route reads those
directly.
"""

from __future__ import annotations

import re
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterator, List, Optional

MAX_ERROR_CHARS = 300

# userinfo in a URL ("scheme://user:secret@host") and key-like query parameters.
_URL_USERINFO = re.compile(r"(?i)\b([a-z][a-z0-9+.\-]*://)[^/\s@]+@")
_SECRET_PARAMS = re.compile(r"(?i)\b(api[_-]?key|apikey|token|access_token|password|secret)=([^&\s'\"]+)")
_BEARER = re.compile(r"(?i)\bbearer\s+[a-z0-9._\-]+")


def redact(text: str) -> str:
    """The text with URL credentials, key/token parameters and bearer tokens blanked out."""
    text = _URL_USERINFO.sub(r"\1***@", text)
    text = _SECRET_PARAMS.sub(lambda m: f"{m.group(1)}=***", text)
    return _BEARER.sub("Bearer ***", text)


def error_text(exc: BaseException) -> str:
    """A short, redacted sentence for an exception: its message, else its type name."""
    message = " ".join(str(exc).split()) or type(exc).__name__
    message = redact(message)
    if len(message) > MAX_ERROR_CHARS:
        message = message[: MAX_ERROR_CHARS - 1] + "…"
    return message


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value is not None else None


@dataclass
class JobRecord:
    id: str
    label: str
    description: str
    enabled: bool = True
    # Why it is not doing anything right now ("Turned off in Settings"), or None.
    note: Optional[str] = None
    running: bool = False
    last_started_at: Optional[datetime] = None
    last_finished_at: Optional[datetime] = None
    result: Optional[str] = None  # "ok" | "failed"
    summary: Optional[str] = None
    last_error: Optional[str] = None
    last_error_at: Optional[datetime] = None
    runs: int = 0
    failures: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "description": self.description,
            "enabled": self.enabled,
            "note": self.note,
            "running": self.running,
            "lastStartedAt": _iso(self.last_started_at),
            "lastFinishedAt": _iso(self.last_finished_at),
            "result": self.result,
            "summary": self.summary,
            "lastError": self.last_error,
            "lastErrorAt": _iso(self.last_error_at),
            "runs": self.runs,
            "failures": self.failures,
        }


@dataclass
class _Run:
    """Handed to the body of ``track``: set ``summary`` before the block ends."""

    summary: Optional[str] = None
    # Leave the record alone (an idle tick that did no work).
    skip: bool = False


class JobStatusRegistry:
    def __init__(self, clock: Callable[[], datetime] = _utc_now) -> None:
        self.clock = clock
        self._jobs: Dict[str, JobRecord] = {}
        self._lock = threading.Lock()

    def define(self, job_id: str, label: str, description: str, enabled: bool = True) -> JobRecord:
        """Register a job (idempotent: a second call keeps the history and state, updates the wording)."""
        with self._lock:
            record = self._jobs.get(job_id)
            if record is None:
                record = JobRecord(id=job_id, label=label, description=description, enabled=enabled)
                self._jobs[job_id] = record
            else:
                record.label, record.description = label, description
            return record

    def _get(self, job_id: str) -> JobRecord:
        record = self._jobs.get(job_id)
        if record is None:
            record = JobRecord(id=job_id, label=job_id, description="")
            self._jobs[job_id] = record
        return record

    def set_state(self, job_id: str, *, enabled: Optional[bool] = None, note: Optional[str] = None) -> None:
        with self._lock:
            record = self._get(job_id)
            if enabled is not None:
                record.enabled = enabled
            record.note = note

    def started(self, job_id: str) -> None:
        with self._lock:
            record = self._get(job_id)
            record.running = True
            record.last_started_at = self.clock()
            record.runs += 1

    def finished(self, job_id: str, summary: Optional[str] = None, *, still_running: bool = False) -> None:
        """A run (or, for a job that never ends, one piece of work) finished without an error."""
        with self._lock:
            record = self._get(job_id)
            record.running = still_running
            record.last_finished_at = self.clock()
            record.result = "ok"
            if summary is not None:
                record.summary = summary

    def failed(self, job_id: str, error: BaseException | str, *, still_running: bool = False) -> None:
        text = error if isinstance(error, str) else error_text(error)
        with self._lock:
            record = self._get(job_id)
            now = self.clock()
            record.running = still_running
            record.last_finished_at = now
            record.result = "failed"
            record.last_error = redact(text)[:MAX_ERROR_CHARS]
            record.last_error_at = now
            record.failures += 1

    def stopped(self, job_id: str) -> None:
        """Cancelled (shutdown): no longer running, result unchanged."""
        with self._lock:
            self._get(job_id).running = False

    @contextmanager
    def track(self, job_id: str) -> Iterator[_Run]:
        """Record one run of the block: started, then finished (with ``run.summary``) or failed.

        The exception is re-raised; a cancellation only clears ``running``.
        """
        run = _Run()
        self.started(job_id)
        try:
            yield run
        except BaseException as exc:  # noqa: BLE001 - re-raised below
            if isinstance(exc, Exception):
                self.failed(job_id, exc)
            else:
                self.stopped(job_id)
            raise
        else:
            self.finished(job_id, run.summary)

    def get(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            record = self._jobs.get(job_id)
            return record.to_dict() if record else None

    def snapshot(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [record.to_dict() for record in self._jobs.values()]

    def reset(self) -> None:
        """For tests."""
        with self._lock:
            self._jobs.clear()


def count_summary(counts: Dict[str, Any], labels: Dict[str, str], empty: str = "Nothing to do") -> str:
    """ "3 files marked gone, 1 closed" from a counts dict, in the order of ``labels``; zeros left out."""
    parts = []
    for key, label in labels.items():
        value = counts.get(key)
        if isinstance(value, (int, float)) and value:
            parts.append(f"{int(value)} {label}")
    return ", ".join(parts) if parts else empty


# The jobs main.py starts, in the order Settings lists them.
INBOX_AUTO_PROCESSOR = "inbox_auto_processor"
MISSING_FILES = "missing_files"
RETENTION = "retention"
CONTENT_VERIFY = "content_verify"
PROPOSAL_REFRESH = "proposal_refresh"

job_status = JobStatusRegistry()


def define_standard_jobs(registry: JobStatusRegistry = job_status) -> None:
    registry.define(
        INBOX_AUTO_PROCESSOR, "Inbox auto-processor",
        "Matches new files in the ingest folder and files the confident ones into the library. "
        "Also retries failed Inbox items and restarts the watcher if it stopped.",
    )
    registry.define(
        MISSING_FILES, "\"File is gone\" clean-up",
        "Marks Inbox items whose file has left the ingest folder, and closes the ones already in the library.",
    )
    registry.define(
        RETENTION, "Retention / purge",
        "Deletes expired sign-ins, old history, old finished Inbox items and old records of deleted items.",
    )
    registry.define(
        CONTENT_VERIFY, "Content check",
        "Checks Inbox matches against the video itself (on-screen text and dialogue).",
    )
    registry.define(
        PROPOSAL_REFRESH, "Inbox match refresh",
        "Recomputes the suggested matches of the Inbox once after the server starts.",
    )
