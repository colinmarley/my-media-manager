"""
Settings > Export: the catalog as CSV files. Signed in.

  GET /api/export/titles.csv   movies and series
  GET /api/export/media.csv    discs and tapes, with their box, titles, storage and loan

The rules (columns, BOM, formula-safe cells) are in services/catalog_export.py.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from api.mobile_auth import require_any_auth
from db.database import get_db
from services import catalog_export

router = APIRouter(prefix="/api/export", tags=["Export"], dependencies=[Depends(require_any_auth)])


def _csv_response(text: str, name: str) -> Response:
    filename = f"{name}-{date.today().isoformat()}.csv"
    return Response(
        content=text.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
    )


@router.get("/titles.csv")
async def export_titles(db: AsyncSession = Depends(get_db)) -> Response:
    return _csv_response(await catalog_export.titles_csv(db), "titles")


@router.get("/media.csv")
async def export_media(db: AsyncSession = Depends(get_db)) -> Response:
    return _csv_response(await catalog_export.media_csv(db), "discs-and-tapes")
