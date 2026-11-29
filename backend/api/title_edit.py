"""
Edit a library title from its page.

- ``GET /api/catalog/media/{media_type}/{media_id}/edit`` — the values the
  form starts from: ``{id, catalogType, mediaType, values, types}``.
- ``PATCH /api/catalog/media/{media_type}/{media_id}`` — body with any of
  ``title``, ``year``, ``type``, ``imdbId``, ``tmdbId`` and ``refresh``
  (fetch plot, cast and ratings again from IMDb / TMDB). Returns
  ``{id, catalogType, mediaType, record, changed, refreshed}``. A value that
  cannot be used is a 422 ``{field, message}``; an IMDb id another title
  already has is a 409.
- ``POST /api/catalog/metadata-lookup`` ``{catalogType, imdbId?, tmdbId?,
  title?, year?}`` — what IMDb / TMDB call the title, to fill the form.
  Saves nothing.

``media_type`` / ``media_id`` resolve as on the detail route
(api/media_files.py). The rules are in services/title_edit.py. Files are not
renamed: the To-Do list picks up names that no longer match.
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api import catalog as catalog_api
from api.media_files import derive_media_type, resolve_record
from api.mobile_auth import require_any_auth
from db.database import get_db
from db.models import Movie, Series
from services import attention_service, title_edit
from services.catalog_stats import _release_year
from services.metadata_enrichment_service import metadata_enrichment_service
from utils.logging import logger

router = APIRouter(
    prefix="/api/catalog",
    tags=["Catalog"],
    dependencies=[Depends(require_any_auth)],
)


def _edit_error(error: title_edit.EditError) -> HTTPException:
    return HTTPException(status_code=422, detail={"field": error.field, "message": error.message})


async def fetch_provider_data(
    kind: str,
    *,
    imdb_id: Optional[str],
    tmdb_id: Optional[str],
    title: Optional[str] = None,
    year: Optional[int] = None,
) -> tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """``(omdb, tmdb)`` answers for a title; either is None when the provider has nothing.

    With ids, each provider is asked by id (TMDB by the IMDb id when it has no
    id of its own). Without any id the title and year are searched.
    """
    service = metadata_enrichment_service
    by_title = not imdb_id and not tmdb_id

    def work() -> tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        tmdb = None
        if tmdb_id:
            tmdb = service.fetch_tmdb_metadata(tmdb_id, None, None, kind)
        elif imdb_id:
            tmdb = service.find_tmdb_by_imdb(imdb_id, kind)
        elif title:
            tmdb = service.fetch_tmdb_metadata(None, title, year, kind)
        resolved_imdb = imdb_id
        if not resolved_imdb and tmdb:
            external = tmdb.get("external_ids") if isinstance(tmdb.get("external_ids"), dict) else {}
            resolved_imdb = tmdb.get("imdb_id") or external.get("imdb_id")
        omdb = None
        if resolved_imdb:
            omdb = service.fetch_omdb_metadata(resolved_imdb, None, None, kind)
        elif by_title and title:
            omdb = service.fetch_omdb_metadata(None, title, year, kind)
        return omdb, tmdb

    return await asyncio.to_thread(work)


def _people(omdb: Dict[str, Any], key: str) -> list[str]:
    value = omdb.get(key)
    if not isinstance(value, str) or value in ("", "N/A"):
        return []
    return [name.strip() for name in value.split(",") if name.strip()]


def with_people(record: Dict[str, Any], omdb: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Directors, writers and cast from a fresh OMDb answer, in the shapes the title page reads."""
    if not omdb:
        return record
    after = dict(record)
    directors = _people(omdb, "Director")
    if directors:
        after["directors"] = [{"name": name, "fullName": name} for name in directors]
    writers = _people(omdb, "Writer")
    if writers:
        after["writers"] = writers
    cast = _people(omdb, "Actors")
    if cast:
        after["topCast"] = [{"actorName": name} for name in cast]
    return after


@router.get("/media/{media_type}/{media_id}/edit")
async def get_title_edit(media_type: str, media_id: str, db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    kind, row, record, _ = await resolve_record(db, media_type, media_id)
    current_type = derive_media_type(record)
    return {
        "id": row.id,
        "catalogType": kind,
        "mediaType": current_type,
        "values": title_edit.current_values(kind, record, year=_release_year(row), media_type=current_type),
        "types": ["series"] if kind == "series" else list(title_edit.MOVIE_TYPES),
        "lookupAvailable": bool(metadata_enrichment_service.omdb_api_key or metadata_enrichment_service.tmdb_api_key),
    }


@router.patch("/media/{media_type}/{media_id}")
async def patch_title(
    media_type: str,
    media_id: str,
    body: Dict[str, Any],
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    kind, row, record, _ = await resolve_record(db, media_type, media_id)
    try:
        edit = title_edit.validate(kind, body)
    except title_edit.EditError as error:
        raise _edit_error(error) from error

    current_type = derive_media_type(record)
    after, changed = title_edit.apply(kind, record, edit, year=_release_year(row), media_type=current_type)

    new_imdb = title_edit.imdb_of(after)
    if "imdbId" in changed and new_imdb:
        model = Series if kind == "series" else Movie
        clash = (await db.execute(
            select(model).where(model.imdb_id == new_imdb, model.id != row.id).limit(1)
        )).scalar_one_or_none()
        if clash is not None:
            raise HTTPException(
                status_code=409,
                detail={
                    "field": "imdbId",
                    "message": f"{clash.title} already has the IMDb ID {new_imdb}.",
                    "existingId": clash.id,
                },
            )

    refreshed = None
    if body.get("refresh"):
        omdb, tmdb = await fetch_provider_data(
            kind,
            imdb_id=new_imdb,
            tmdb_id=title_edit.tmdb_of(after),
            title=after.get("title"),
            year=edit.year if edit.has("year") else _release_year(row),
        )
        after = with_people(title_edit.merge_provider_data(kind, after, omdb, tmdb), omdb)
        refreshed = {"imdb": bool(omdb), "tmdb": bool(tmdb)}

    if not changed and not refreshed:
        return {
            "id": row.id, "catalogType": kind, "mediaType": current_type,
            "record": record, "changed": [], "refreshed": None,
        }

    after.pop("id", None)
    if kind == "series":
        catalog_api.apply_series_body(row, after)
    else:
        catalog_api.apply_movie_body(row, after)
    # The document is the whole truth here: a dropped provider answer or id must not linger in its column.
    row.omdb_data = after.get("omdbData") or {}
    row.tmdb_data = after.get("tmdbData") or {}
    row.imdb_id = title_edit.imdb_of(after)
    row.tmdb_id = title_edit.tmdb_of(after)

    await db.commit()
    await db.refresh(row)
    attention_service.invalidate_summary()
    logger.info("Title edited", kind=kind, id=row.id, changed=changed, refreshed=refreshed)

    saved = catalog_api._row_to_dict(row)
    return {
        "id": row.id,
        "catalogType": kind,
        "mediaType": derive_media_type(saved),
        "record": saved,
        "changed": changed,
        "refreshed": refreshed,
    }


@router.post("/metadata-lookup")
async def metadata_lookup(body: Dict[str, Any]) -> Dict[str, Any]:
    kind = "series" if body.get("catalogType") == "series" else "movie"
    try:
        edit = title_edit.validate(kind, {k: body[k] for k in ("imdbId", "tmdbId", "year") if k in body})
    except title_edit.EditError as error:
        raise _edit_error(error) from error
    imdb_id = edit.imdb_id if edit.has("imdbId") else None
    tmdb_id = edit.tmdb_id if edit.has("tmdbId") else None
    title = body.get("title").strip() if isinstance(body.get("title"), str) else None
    if not (imdb_id or tmdb_id or title):
        raise HTTPException(status_code=422, detail={"field": "imdbId", "message": "Enter an IMDb ID, a TMDB ID or a title to look up."})
    service = metadata_enrichment_service
    if not (service.omdb_api_key or service.tmdb_api_key):
        raise HTTPException(status_code=503, detail={"message": "No IMDb (OMDb) or TMDB key is set on the server, so titles cannot be looked up."})
    omdb, tmdb = await fetch_provider_data(
        kind, imdb_id=imdb_id, tmdb_id=tmdb_id, title=title, year=edit.year if edit.has("year") else None,
    )
    return title_edit.provider_summary(kind, omdb, tmdb)
