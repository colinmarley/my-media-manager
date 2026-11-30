"""
Settings > Status: what the app depends on, and what the background jobs did last. Signed in.

  GET|POST /api/system/connections   runs every check now (at once, short time-outs):
                                {checkedAt, connections: [{id, label, status, detail, error,
                                checkedAt, lastOkAt, lastError, lastErrorAt}]}
                                status: ok | unreachable | not_configured
  GET /api/system/jobs          {jobs: [{id, label, description, enabled, note, running,
                                lastStartedAt, lastFinishedAt, result, summary, lastError,
                                lastErrorAt}]}
  GET /api/system/setup         the Home checklist's server-side steps, all cheap (no network):
                                {ingestFolder, libraryFolder, metadataKey, ripperConfigured,
                                checklistDismissed} (booleans)
  PUT /api/system/setup/checklist   {dismissed: bool}: hide the finished checklist for good

Nothing here returns a key, a token or a URL (services/connection_checks.py). /health stays
the public, cheap liveness check.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.mobile_auth import require_any_auth
from config.settings import settings
from db.database import get_db
from db.models import AppConfig
from services import connection_checks, episode_sync, tmdb_backfill
from services.job_status import count_summary, define_standard_jobs, job_status
from utils.logging import logger

router = APIRouter(prefix="/api/system", tags=["System status"], dependencies=[Depends(require_any_auth)])


@router.get("/connections")
@router.post("/connections")  # the web app's "Check again" (POST lets it allow a longer wait)
async def get_connections() -> Dict[str, Any]:
    return await connection_checks.monitor.run()


_INVENTORY_COUNTS = {
    "seenFiles": "files seen",
    "newFiles": "new",
    "changedFiles": "changed",
    "movedFiles": "moved",
    "markedMissing": "marked missing",
    "reappeared": "back again",
    "linked": "linked to a title",
    "probed": "probed",
}


def inventory_job(status: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The library check's own status (services/library_inventory_service.py) as a job row."""
    status = status or {}
    phase = status.get("phase")
    finished = status.get("finishedAt")
    result = None
    if finished and not status.get("running"):
        result = "failed" if phase == "failed" or status.get("lastError") else "ok"
    enabled = bool(settings.inventory_enabled)
    return {
        "id": "inventory",
        "label": "Library check",
        "description": "Walks the library folders, records new, moved and missing files and links them to titles.",
        "enabled": enabled,
        "note": None if enabled else "The schedule is off on the server (a check can still be started by hand)",
        "running": bool(status.get("running")),
        "lastStartedAt": status.get("startedAt"),
        "lastFinishedAt": finished,
        "result": "stopped" if phase == "cancelled" else result,
        "summary": count_summary(status.get("counts") or {}, _INVENTORY_COUNTS, empty="No changes")
        if finished else None,
        "lastError": status.get("lastError"),
        "lastErrorAt": finished if status.get("lastError") else None,
    }


def episodes_job(status: Dict[str, Any]) -> Dict[str, Any]:
    """The "Fetch episodes for all series" run (Settings > Episodes) as a job row."""
    state = status.get("state")
    result = {"done": "ok", "failed": "failed"}.get(state)
    summary = None
    if state in ("done", "failed", "running"):
        summary = (
            f"{status.get('done', 0)} of {status.get('total', 0)} series: {status.get('synced', 0)} fetched, "
            f"{status.get('skipped', 0)} skipped, {status.get('failed', 0)} failed"
        )
    error = status.get("error")
    if not error and status.get("failures"):
        first = status["failures"][0]
        error = f"{first.get('title')}: {first.get('error')}"
    return {
        "id": "episode_fetch",
        "label": "Fetch episodes for all series",
        "description": "Runs in the background when started from Settings > Metadata.",
        "enabled": episode_sync.tmdb_configured(),
        "note": None if episode_sync.tmdb_configured() else "Needs a TMDB key on the server",
        "running": state == "running",
        "lastStartedAt": status.get("startedAt"),
        "lastFinishedAt": status.get("finishedAt"),
        "result": result,
        "summary": summary,
        "lastError": error,
        "lastErrorAt": status.get("finishedAt") if error else None,
    }


def tmdb_backfill_job(status: Dict[str, Any]) -> Dict[str, Any]:
    """The "Fill in missing TMDB IDs" run (Settings > Metadata) as a job row."""
    state = status.get("state")
    result = {"done": "ok", "failed": "failed", "stopped": "stopped"}.get(state)
    summary = None
    if state in ("done", "failed", "running", "stopped"):
        summary = (
            f"{status.get('done', 0)} of {status.get('total', 0)} titles: "
            f"{status.get('filled', 0) + status.get('copied', 0)} filled in, "
            f"{status.get('undecided', 0) + status.get('notFound', 0)} left for you, "
            f"{status.get('failed', 0)} failed"
        )
    error = status.get("error")
    configured = episode_sync.tmdb_configured()
    return {
        "id": "tmdb_backfill",
        "label": "Fill in missing TMDB IDs",
        "description": "Runs in the background when started from Settings > Metadata.",
        "enabled": configured,
        "note": None if configured else "Needs a TMDB key on the server",
        "running": state == "running",
        "lastStartedAt": status.get("startedAt"),
        "lastFinishedAt": status.get("finishedAt"),
        "result": result,
        "summary": summary,
        "lastError": error,
        "lastErrorAt": status.get("finishedAt") if error else None,
    }


@router.get("/jobs")
async def get_jobs(request: Request) -> Dict[str, List[Dict[str, Any]]]:
    define_standard_jobs()  # rows exist even before a job first reports
    jobs = job_status.snapshot()
    inventory = getattr(request.app.state, "library_inventory_service", None)
    jobs.append(inventory_job(inventory.status() if inventory is not None else None))
    jobs.append(episodes_job(episode_sync.runner.status()))
    jobs.append(tmdb_backfill_job(tmdb_backfill.runner.status()))
    return {"jobs": jobs}


# ---------------------------------------------------------------------------
# the Home checklist
# ---------------------------------------------------------------------------

# app_config key for small preferences of the web app ({"homeChecklistDismissed": true}).
UI_PREFERENCES_KEY = "ui_preferences"


async def load_ui_preferences(db: AsyncSession) -> Dict[str, Any]:
    result = await db.execute(select(AppConfig).where(AppConfig.key == UI_PREFERENCES_KEY))
    row = result.scalar_one_or_none()
    if row is None:
        return {}
    try:
        data = json.loads(row.value)
    except (TypeError, ValueError):
        logger.warning("Ignoring stored web app preferences that are not JSON")
        return {}
    return data if isinstance(data, dict) else {}


async def save_ui_preferences(db: AsyncSession, data: Dict[str, Any]) -> None:
    result = await db.execute(select(AppConfig).where(AppConfig.key == UI_PREFERENCES_KEY))
    row = result.scalar_one_or_none()
    serialized = json.dumps(data)
    if row is not None:
        row.value = serialized
    else:
        db.add(AppConfig(key=UI_PREFERENCES_KEY, value=serialized))
    await db.commit()


@router.get("/setup")
async def get_setup(db: AsyncSession = Depends(get_db)) -> Dict[str, bool]:
    """
    The checklist steps only the server can answer. A folder counts once it is set and exists;
    a metadata key once OMDb or TMDB has a key (not tested here: Settings > Status does that).
    The watcher, the first disc and reaching the ripper come from routes the page already reads.
    """
    ingest = await connection_checks.check_ingest_folders()
    library = await connection_checks.check_library_folder()
    preferences = await load_ui_preferences(db)
    return {
        "ingestFolder": ingest.status == connection_checks.OK,
        "libraryFolder": library.status == connection_checks.OK,
        "metadataKey": bool(settings.omdb_api_key or settings.tmdb_api_key),
        "ripperConfigured": bool((settings.disc_ripper_url or "").strip()),
        "checklistDismissed": bool(preferences.get("homeChecklistDismissed")),
    }


class ChecklistDismissal(BaseModel):
    dismissed: bool


@router.put("/setup/checklist")
async def put_setup_checklist(body: ChecklistDismissal, db: AsyncSession = Depends(get_db)) -> Dict[str, bool]:
    preferences = await load_ui_preferences(db)
    preferences["homeChecklistDismissed"] = body.dismissed
    await save_ui_preferences(db, preferences)
    return {"checklistDismissed": body.dismissed}
