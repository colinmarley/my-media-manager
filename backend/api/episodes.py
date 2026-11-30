"""
Episodes
========
Seasons and episodes of a series from TMDB, and which ones have a file.
The rules are in services/episode_sync.py.

  GET  /api/catalog/series/{id}/episodes        seasons with episodes: number, title, air date,
                                                state (have / missing / upcoming), file ids
  POST /api/catalog/series/{id}/episodes/sync   fetch this series from TMDB now (auth): counts,
                                                or {status: "skipped", reason, message}
  POST /api/catalog/episodes/sync-all           fetch every series in the background (auth);
                                                409 while a run is going
  GET  /api/catalog/episodes/sync-all/status    that run: state, done / total, failures, skips

``{id}`` is the series id or its IMDb id, as on the title page.
"""

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from api.mobile_auth import require_any_auth
from db.database import get_db
from services import episode_sync

router = APIRouter(prefix="/api/catalog", tags=["Episodes"])

NO_KEY = "No TMDB key is set on the server, so episodes cannot be fetched."


async def _series(db: AsyncSession, series_id: str):
    row = await episode_sync.find_series(db, series_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Series not found")
    return row


@router.get("/series/{series_id}/episodes")
async def get_series_episodes(series_id: str, db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    return await episode_sync.series_episodes(db, await _series(db, series_id))


@router.post("/series/{series_id}/episodes/sync", dependencies=[Depends(require_any_auth)])
async def sync_series_episodes(series_id: str, db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    series = await _series(db, series_id)
    tmdb_id, imdb_id = episode_sync.series_ids(series)
    if not tmdb_id and not imdb_id:
        return {
            "seriesId": series.id, "status": "skipped", "reason": "no_ids",
            "message": episode_sync.SKIP_MESSAGES["no_ids"],
        }
    client = episode_sync.open_client()
    if client is None:
        raise HTTPException(status_code=503, detail=NO_KEY)
    try:
        async with client:
            return await episode_sync.sync_series(db, series.id, client)
    except episode_sync.SyncBusy:
        raise HTTPException(status_code=409, detail="This series is being fetched already. Try again in a minute.") from None
    except episode_sync.TmdbError as exc:
        raise HTTPException(status_code=502, detail=f"Could not fetch from TMDB: {exc}") from None


@router.post("/episodes/sync-all", dependencies=[Depends(require_any_auth)])
async def sync_all_episodes() -> Dict[str, Any]:
    runner = episode_sync.runner
    if not episode_sync.tmdb_configured():
        raise HTTPException(status_code=503, detail=NO_KEY)
    if not runner.start():
        raise HTTPException(status_code=409, detail={"message": "Episodes are being fetched already.", "status": runner.status()})
    return runner.status()


@router.get("/episodes/sync-all/status")
async def sync_all_status() -> Dict[str, Any]:
    return episode_sync.runner.status()
