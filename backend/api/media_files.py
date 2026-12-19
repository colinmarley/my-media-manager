"""
Every file of a library title, with its technical metadata and source disc / tape.

- ``GET /api/catalog/media/{media_type}/{media_id}/detail`` —
  ``{record, mediaType, catalogType, discs, tapes, files, summary}``: the
  catalog record (same shape as ``GET /api/catalog/movies/{id}`` /
  ``series/{id}``), its discs and tapes (same as
  ``GET /api/catalog/media/{type}/{id}/discs``), its files grouped, and counts.
- ``GET /api/catalog/media/{media_type}/{media_id}/files`` — the grouped files
  and counts only.
- ``PATCH /api/catalog/media-files/{file_id}/review`` ``{needsReview, note?}`` —
  set or clear a file's review flag; returns the file DTO.
- ``POST /api/catalog/media-files/{file_id}/rename-canonical?dryRun=true|false``
  — the file's canonical name (dry run, the default) or the rename itself
  (services/canonical_rename.py).
- ``POST /api/catalog/media-files/{file_id}/extra-type?dryRun=true|false``
  ``{category, name?, scope?, season?}`` — where an extra goes for another
  type, name or season (dry run, the default) or the move itself
  (services/extra_type_change.py).
- ``DELETE /api/catalog/media-files/{file_id}`` — forget the record of a file
  that is gone from disk. Refused (409) while the file is still there.

``media_type`` is what the web UI routes with: ``movie`` and ``series``, or a
type it derives from the record (``documentary``, ``live_performance``,
``home_video``, ``needs_review``; all rows of ``movies`` / ``series``).
``media_id`` is the record id or an IMDb id. The record is found the way the
detail page finds it (``useMediaDetailRecord``): the first movie, then series,
whose id or IMDb id matches and whose derived type is ``media_type``.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from api import catalog as catalog_api
from api.mobile_auth import require_any_auth
from db.database import get_db
from db.models import Disc, MediaFile, Movie, Series, Tape

router = APIRouter(
    prefix="/api/catalog",
    tags=["Catalog"],
    dependencies=[Depends(require_any_auth)],
)

ROUTE_TYPES = ("movie", "series", "documentary", "live_performance", "home_video", "needs_review")
_SERIES_ALIASES = ("episode", "tv")
MOVIE_ASSIGNED_TYPES = ("movie", "documentary", "live_performance", "home_video")
SERIES_ASSIGNED_TYPES = ("episode", "series", "tv")


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def _string(obj: Dict[str, Any], key: str) -> Optional[str]:
    value = obj.get(key)
    return value if isinstance(value, str) else None


def derive_media_type(record: Dict[str, Any]) -> str:
    """Port of the web UI's ``getMediaType`` (libraryHelpers.ts) over a catalog record."""
    explicit = _string(record, "mediaType")
    if explicit in ("series", "episode", "tv"):
        return "series"
    sub_type = _string(record, "mediaSubType") or _string(record, "subType")
    if sub_type in ("documentary", "live_performance", "home_video"):
        return sub_type
    if sub_type == "movie" and not isinstance(record.get("seasons"), list):
        return "movie"  # set on the title page: it wins over the folder the title is filed in

    def from_folder(folder: Optional[str]) -> Optional[str]:
        if not folder:
            return None
        normalised = folder.replace("\\", "/")
        if "_NeedsReview" in normalised:
            return "needs_review"
        if "Documentaries/" in normalised:
            return "documentary"
        if "Live Performances/" in normalised:
            return "live_performance"
        if "Home Videos/" in normalised:
            return "home_video"
        if "/TV Shows/" in normalised or "/Shows/" in normalised:
            return "series"
        return None

    direct = from_folder(_string(record, "folderPath"))
    if direct:
        return direct
    jellyfin = record.get("jellyfinInfo")
    if isinstance(jellyfin, dict):
        derived = from_folder(_string(jellyfin, "folderPath"))
        if derived:
            return derived
    return "series" if isinstance(record.get("seasons"), list) else "movie"


def record_matches(record: Dict[str, Any], media_id: str) -> bool:
    """``useMediaDetailRecord``'s id test: the record id or any of its IMDb id fields."""
    external = record.get("externalIds") if isinstance(record.get("externalIds"), dict) else {}
    return media_id in (
        record.get("id"),
        _string(external, "imdbId"),
        _string(record, "imdbID"),
        _string(record, "imdbId"),
    )


def pick_record(
    candidates: List[Tuple[str, Any, Dict[str, Any]]],
    route_type: str,
    media_id: str,
) -> Optional[Tuple[str, Any, Dict[str, Any]]]:
    """The candidate the detail page would show: ``(table kind, row, record)``.

    ``candidates`` are rows whose id or an IMDb id equals ``media_id``, in the
    page's order (movies by title, then series by title). The page's rule
    first: derived type equal to the route type and the id / IMDb field match.
    Then, leniently (the page would show "not found"): a typed match found
    only through the ``imdb_id`` column, then the first candidate from the
    table the route type lives in (``needs_review``: either table).
    """
    typed = [c for c in candidates if derive_media_type(c[2]) == route_type]
    for candidate in typed:
        if record_matches(candidate[2], media_id):
            return candidate
    if typed:
        return typed[0]  # matched by the imdb_id column only
    wanted = {"series": ("series",), "needs_review": ("movie", "series")}.get(route_type, ("movie",))
    for candidate in candidates:
        if candidate[0] in wanted:
            return candidate
    return None


def _sort_name(dto: Dict[str, Any]) -> str:
    return str(dto.get("fileName") or dto.get("filePath") or "").lower()


def group_files(files: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Split file DTOs into ``main`` / ``versions`` / ``extras`` / ``other`` and ``seasons``.

    A file with a season number, or an episode, goes under its season:
    ``{seasonNumber, episodes, extras, other}`` (episodes by number). Seasons
    are ascending, with an unknown season (null) last.
    """
    groups: Dict[str, Any] = {"main": [], "versions": [], "extras": [], "other": [], "seasons": []}
    seasons: Dict[Any, Dict[str, Any]] = {}
    for dto in files:
        role = dto.get("role")
        season = dto.get("seasonNumber")
        if season is not None or role == "episode":
            bucket = seasons.setdefault(
                season, {"seasonNumber": season, "episodes": [], "extras": [], "other": []}
            )
            if role == "episode":
                bucket["episodes"].append(dto)
            elif role == "extra":
                bucket["extras"].append(dto)
            else:
                bucket["other"].append(dto)
            continue
        key = {"main": "main", "version": "versions", "extra": "extras"}.get(role or "", "other")
        groups[key].append(dto)
    for key in ("main", "versions", "extras", "other"):
        groups[key].sort(key=_sort_name)
    for bucket in seasons.values():
        bucket["episodes"].sort(
            key=lambda d: (d.get("episodeNumber") is None, d.get("episodeNumber") or 0, _sort_name(d))
        )
        bucket["extras"].sort(key=_sort_name)
        bucket["other"].sort(key=_sort_name)
    groups["seasons"] = [
        seasons[key] for key in sorted(seasons, key=lambda s: (s is None, s if s is not None else 0))
    ]
    return groups


def summarize_files(files: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {
        "fileCount": len(files),
        "totalSize": sum(int(f.get("fileSize") or 0) for f in files),
        "missingCount": sum(1 for f in files if f.get("isAvailable") is False),
        "unprobedCount": sum(1 for f in files if not f.get("probedAt")),
    }


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

def _imdb_match(model: Any, media_id: str):
    return or_(
        model.id == media_id,
        model.imdb_id == media_id,
        model.raw_data["imdbId"].astext == media_id,
        model.raw_data["imdbID"].astext == media_id,
        model.raw_data["externalIds"]["imdbId"].astext == media_id,
    )


async def resolve_record(db: AsyncSession, media_type: str, media_id: str) -> Tuple[str, Any, Dict[str, Any], str]:
    """``(table kind, row, record, route type)`` or 400 / 404."""
    route_type = "series" if media_type in _SERIES_ALIASES else media_type
    if route_type not in ROUTE_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"media_type must be one of: {', '.join(ROUTE_TYPES)}",
        )
    candidates: List[Tuple[str, Any, Dict[str, Any]]] = []
    for kind, model in (("movie", Movie), ("series", Series)):
        result = await db.execute(select(model).where(_imdb_match(model, media_id)).order_by(model.title))
        for row in result.scalars().all():
            candidates.append((kind, row, catalog_api._row_to_dict(row)))
    picked = pick_record(candidates, route_type, media_id)
    if picked is None:
        raise HTTPException(status_code=404, detail=f"No {route_type} found for {media_id}")
    kind, row, record = picked
    return kind, row, record, route_type


async def files_for_record(db: AsyncSession, kind: str, row: Any) -> List[Dict[str, Any]]:
    """File DTOs linked to the title: by ``movie_id`` / ``series_id``, plus rows
    not linked yet whose legacy ``assigned_to_id`` names it."""
    ids = [value for value in (row.id, getattr(row, "imdb_id", None)) if value]
    if kind == "series":
        condition = or_(
            MediaFile.series_id == row.id,
            and_(
                MediaFile.series_id.is_(None),
                MediaFile.movie_id.is_(None),
                MediaFile.assigned_to_id.in_(ids),
                MediaFile.assigned_to_type.in_(SERIES_ASSIGNED_TYPES),
            ),
        )
    else:
        condition = or_(
            MediaFile.movie_id == row.id,
            and_(
                MediaFile.movie_id.is_(None),
                MediaFile.series_id.is_(None),
                MediaFile.assigned_to_id.in_(ids),
                MediaFile.assigned_to_type.in_(MOVIE_ASSIGNED_TYPES),
            ),
        )
    result = await db.execute(select(MediaFile).where(condition).order_by(MediaFile.file_path))
    rows = list(result.scalars().all())

    disc_ids = sorted({r.disc_id for r in rows if r.disc_id})
    tape_ids = sorted({r.tape_id for r in rows if r.tape_id})
    discs: Dict[str, Any] = {}
    tapes: Dict[str, Any] = {}
    if disc_ids:
        discs = {d.id: d for d in (await db.execute(select(Disc).where(Disc.id.in_(disc_ids)))).scalars().all()}
    if tape_ids:
        tapes = {t.id: t for t in (await db.execute(select(Tape).where(Tape.id.in_(tape_ids)))).scalars().all()}
    return [
        catalog_api._media_file_to_dict(r, disc=discs.get(r.disc_id), tape=tapes.get(r.tape_id))
        for r in rows
    ]


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@router.get("/media/{media_type}/{media_id}/detail")
async def get_media_detail(media_type: str, media_id: str, db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    kind, row, record, route_type = await resolve_record(db, media_type, media_id)
    files = await files_for_record(db, kind, row)
    links = await catalog_api.discs_and_tapes_for_media(db, kind, row.id)
    return {
        "record": record,
        "mediaType": derive_media_type(record),
        "catalogType": kind,
        "discs": links["discs"],
        "tapes": links["tapes"],
        "files": group_files(files),
        "summary": summarize_files(files),
    }


@router.get("/media/{media_type}/{media_id}/files")
async def get_media_files(media_type: str, media_id: str, db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    kind, row, record, _ = await resolve_record(db, media_type, media_id)
    files = await files_for_record(db, kind, row)
    return {
        "mediaId": row.id,
        "mediaType": derive_media_type(record),
        "catalogType": kind,
        **group_files(files),
        "summary": summarize_files(files),
    }


# ---------------------------------------------------------------------------
# Single-file actions
# ---------------------------------------------------------------------------

def _file_error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"type": "MediaFileError", "code": code, "message": message})


async def _file_or_404(db: AsyncSession, file_id: str) -> MediaFile:
    row = await db.get(MediaFile, file_id)
    if row is None:
        raise _file_error(404, "MEDIA_FILE_NOT_FOUND", f"Media file not found: {file_id}")
    return row


async def file_dto(db: AsyncSession, row: MediaFile) -> Dict[str, Any]:
    disc = await db.get(Disc, row.disc_id) if row.disc_id else None
    tape = await db.get(Tape, row.tape_id) if row.tape_id else None
    return catalog_api._media_file_to_dict(row, disc=disc, tape=tape)


class ReviewRequest(BaseModel):
    needsReview: bool
    note: Optional[str] = None


@router.patch("/media-files/{file_id}/review")
async def set_review_flag(file_id: str, body: ReviewRequest, db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    """Flag a file for a second look (``needsReview: true``) or clear the flag.

    Clearing stamps ``reviewedAt``; a ``note`` given either way replaces the
    stored one (omit it to keep the old note).
    """
    from services import attention_service

    row = await _file_or_404(db, file_id)
    row.needs_review = body.needsReview
    if body.note is not None:
        row.review_note = body.note.strip() or None
    row.reviewed_at = None if body.needsReview else datetime.now(timezone.utc)
    await db.commit()
    attention_service.invalidate_summary()
    return await file_dto(db, row)


@router.delete("/media-files/{file_id}")
async def remove_missing_file_record(file_id: str, db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    """Forget a file that is gone from disk for good.

    Only the record goes: nothing on disk is touched. Refused (409) unless the
    last scan marked the file missing, the library share is mounted, and the
    path really is empty, so a stale flag or an unmounted share cannot make
    the library forget a file it still has. Rows that point at the record
    (extras review, rip titles, assignments) are cleaned up by their foreign keys.
    """
    from services import attention_service
    from services.library_inventory_service import default_mount_check

    from services import storage_paths

    row = await _file_or_404(db, file_id)
    # A file still in an ingest folder was never filed. A library scan does not look there, so it
    # can never be marked missing: its own ingest root being present stands in for the scan.
    ingest_root = next(
        (root for root in storage_paths.ingest_roots() if storage_paths.is_within(row.file_path, root)), None,
    ) if row.file_path else None
    if ingest_root is not None:
        if not os.path.isdir(ingest_root):
            raise _file_error(409, "LIBRARY_NOT_MOUNTED", "The ingest folder is not there, so every file in it looks missing. Nothing was removed.")
    elif row.is_available is not False:
        raise _file_error(409, "FILE_NOT_MISSING", "The library does not list this file as missing. Rescan the library first.")
    if not default_mount_check():
        raise _file_error(409, "LIBRARY_NOT_MOUNTED", "The library share is not mounted, so every file looks missing. Nothing was removed.")
    if row.file_path and os.path.exists(row.file_path):
        raise _file_error(409, "FILE_PRESENT", "The file is at its path again. Rescan the library instead of removing the record.")

    removed = {"deleted": row.id, "fileName": row.file_name, "filePath": row.file_path}
    await db.delete(row)
    await db.commit()
    attention_service.invalidate_summary()
    return removed


class ExtraTypeRequest(BaseModel):
    category: str
    # The file name to use (no extension); omitted or empty: the type's default name
    # ("Featurette", "Featurette 2"...) for a file named by rule, else its current name.
    name: Optional[str] = None
    # Shows only: "series" level, or "season" (``season``, else the file's current season).
    scope: Optional[Literal["series", "season"]] = None
    season: Optional[int] = Field(default=None, ge=0)


@router.post("/media-files/{file_id}/extra-type")
async def change_extra_type(
    file_id: str,
    body: ExtraTypeRequest,
    req: Request,
    dry_run: bool = Query(True, alias="dryRun"),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Change the type, name or place of an extra in the library (or make a file of a title folder one).

    The file moves to the Jellyfin extras folder of its type inside its
    current title folder: the movie folder, the series folder, or a season
    folder (``extras_taxonomy.extra_relative_dir``), under ``name`` or a
    default name. Sidecars sharing the stem move with it and a moved ``.nfo``
    gets the new name as its title; the moves (and any folder created) are
    recorded together, so Activity can undo them. The record keeps its id,
    disc / tape link and assignment, and its role / season follow the new
    path. Refused (409 / 422) for a file that is missing, outside the library
    or a title folder, a title's main file or version, an unknown category, a
    name that is taken, or when nothing would change.
    """
    from services import attention_service, canonical_rename, extra_type_change, storage_paths

    row = await _file_or_404(db, file_id)
    try:
        plan = await extra_type_change.plan(
            db, row, body.category.strip(), name=body.name, scope=body.scope, season=body.season,
        )
    except canonical_rename.RenameRefused as exc:
        raise _file_error(exc.status, exc.code, exc.message) from exc

    applied = False
    operations: List[str] = []
    sidecar_errors: List[str] = []
    nfo_title_updated = False
    if not dry_run:
        file_manager = getattr(req.app.state, "file_manager", None)
        if file_manager is None:
            from services.filesystem_manager import FileSystemManager

            file_manager = FileSystemManager()
        try:
            outcome = await extra_type_change.apply(db, plan, file_manager)
        except canonical_rename.RenameRefused as exc:
            raise _file_error(exc.status, exc.code, exc.message) from exc
        row = outcome["row"]
        operations, sidecar_errors = outcome["operations"], outcome["sidecarErrors"]
        nfo_title_updated = outcome["nfoTitleUpdated"]
        applied = True
        attention_service.invalidate_summary()

    return {
        "fileId": row.id,
        "category": plan.category,
        "currentCategory": plan.current_category,
        "currentName": os.path.basename(plan.current_path),
        "newName": os.path.basename(plan.target_path),
        "currentPath": plan.current_path,
        "newPath": plan.target_path,
        "currentRelativePath": storage_paths.to_library_relative(plan.current_path),
        "newRelativePath": storage_paths.to_library_relative(plan.target_path),
        "applied": applied,
        "sidecars": [{"from": src, "to": dst} for src, dst in plan.sidecars],
        "sidecarErrors": sidecar_errors,
        "operations": operations,
        "nfoTitleUpdated": nfo_title_updated,
        "name": plan.name,
        "scope": plan.scope,
        "season": plan.season,
        "file": await file_dto(db, row),
    }


@router.post("/media-files/{file_id}/rename-canonical")
async def rename_canonical(
    file_id: str,
    req: Request,
    dry_run: bool = Query(True, alias="dryRun"),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Rename a linked library file to the library's canonical name.

    The target is the exact PathBuilder name inside the file's current title
    folder (the folder is never renamed or created here; when it is not
    canonical, ``folderMismatch`` says so). Sidecars sharing the file's stem
    move with it. Refused (409 / 422) for files outside the library, missing,
    unlinked, with a role that keeps its own name, or when the target is taken.
    """
    from services import attention_service, canonical_rename

    row = await _file_or_404(db, file_id)
    try:
        plan = await canonical_rename.plan(db, row)
    except canonical_rename.RenameRefused as exc:
        raise _file_error(exc.status, exc.code, exc.message) from exc

    result = plan.result
    applied = False
    operations: List[str] = []
    sidecar_errors: List[str] = []
    current_path, current_rel = plan.current_path, result.current_relative
    if not dry_run and plan.changed:
        if plan.conflict:
            raise HTTPException(status_code=409, detail={
                "type": "MediaFileError", "code": "RENAME_CONFLICT", "message": plan.conflict,
                "conflict": plan.conflict, "canonicalPath": plan.target_path,
            })
        file_manager = getattr(req.app.state, "file_manager", None)
        if file_manager is None:
            from services.filesystem_manager import FileSystemManager

            file_manager = FileSystemManager()
        try:
            outcome = await canonical_rename.apply(db, plan, file_manager)
        except canonical_rename.RenameRefused as exc:
            raise _file_error(exc.status, exc.code, exc.message) from exc
        row = outcome["row"]
        operations, sidecar_errors = outcome["operations"], outcome["sidecarErrors"]
        applied = True
        attention_service.invalidate_summary()

    folder_mismatch = None
    if result.current_folder != result.canonical_folder:
        folder_mismatch = {"current": result.current_folder, "expected": result.canonical_folder}
    return {
        "fileId": row.id,
        "currentPath": current_path,
        "canonicalPath": plan.target_path,
        "currentRelativePath": current_rel,
        "canonicalRelativePath": result.target_relative,
        "changed": plan.changed,
        "applied": applied,
        "conflict": plan.conflict if plan.changed else None,
        "file": await file_dto(db, row),
        # Additive.
        "fullCanonicalRelativePath": result.canonical_relative,
        "folderMismatch": folder_mismatch,
        "detail": " ".join(result.notes) or None,
        "sidecars": [{"from": src, "to": dst} for src, dst in plan.sidecars],
        "sidecarErrors": sidecar_errors,
        "operations": operations,
    }
