"""
Missing TMDB IDs
================
Fill in the TMDB id of movies and series that have none, in the background.
The rules are in services/tmdb_backfill.py. Signed in.

  GET  /api/catalog/tmdb-ids/preview          how many titles a run would look at, and how
                                              (no TMDB calls)
  POST /api/catalog/tmdb-ids/backfill         start a run ({retry: true} also tries the titles
                                              left for a person); 409 while one runs,
                                              503 without a TMDB key
  POST /api/catalog/tmdb-ids/backfill/stop    stop after the title it is on
  GET  /api/catalog/tmdb-ids/backfill/status  that run: state, done / total, counts
  GET  /api/catalog/tmdb-ids/results          {saved, forPerson, other}: per title, what it came to,
                                              with candidates for the undecided ones
  POST /api/catalog/tmdb-ids/results/{kind}/{id}/choose   {tmdbId}: a person's pick

Nothing here returns or logs the TMDB key.
"""

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from api.mobile_auth import require_any_auth
from db.database import get_db
from services import episode_sync, tmdb_backfill

router = APIRouter(prefix="/api/catalog/tmdb-ids", tags=["TMDB IDs"], dependencies=[Depends(require_any_auth)])


@router.get("/preview")
async def preview(db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    return await tmdb_backfill.preview(db)


@router.post("/backfill")
async def start_backfill(body: Dict[str, Any] | None = None) -> Dict[str, Any]:
    runner = tmdb_backfill.runner
    if not episode_sync.tmdb_configured():
        raise HTTPException(status_code=503, detail=tmdb_backfill.NO_KEY)
    if not runner.start(retry=bool((body or {}).get("retry"))):
        raise HTTPException(status_code=409, detail={
            "message": "TMDB IDs are being looked up already.", "status": runner.status(),
        })
    return runner.status()


@router.post("/backfill/stop")
async def stop_backfill() -> Dict[str, Any]:
    tmdb_backfill.runner.stop()
    return tmdb_backfill.runner.status()


@router.get("/backfill/status")
async def backfill_status() -> Dict[str, Any]:
    return tmdb_backfill.runner.status()


@router.get("/results")
async def results(db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    return await tmdb_backfill.list_results(db)


@router.post("/results/{kind}/{record_id}/choose")
async def choose(kind: str, record_id: str, body: Dict[str, Any], db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    try:
        result = await tmdb_backfill.choose(db, kind, record_id, body.get("tmdbId"))
    except tmdb_backfill.ChooseError as exc:
        await db.rollback()
        raise HTTPException(status_code=exc.status, detail=exc.message) from None
    await db.commit()
    return result
