"""
Rip review API — lets a person check each ripped title before it is filed in the
library: an extra's type (deleted scene, trailer, behind-the-scenes...) and name,
or the episode a TV disc's title was assigned to.

Two kinds of pending rows are listed together:

- **Ripped titles held in the ingest queue.** The rip page picks an extra's type
  and assigns episodes by running time, without showing the video, so such a
  title waits in the queue (status ``needs_review``) until a person confirms it
  here (``ingress_hold_rip_extras`` / ``ingress_hold_rip_episodes``). Their id
  is the queue item id. A title can be turned from an extra into an episode or
  back, given another type, name, season or episode; each change re-proposes
  its library path. An extra is filed in its Jellyfin extras folder under its
  name (``featurettes/Making Of.mkv``, see
  ``extras_taxonomy.extra_relative_dir``), an episode as
  ``Show (Year) SxxEyy Title.ext``. Confirming accepts the queue item, which
  files it. ``GET /{id}/contact-sheet`` is a 4x3 sheet of frames to judge it by,
  ``/{id}/preview`` a playable stream.
- **AssignmentExtraFile rows** (older flow, see services/extras_taxonomy.py and
  services/file_organization_service.py::_get_source_files, which only includes
  confirmed extras when organizing an assignment).
"""

import asyncio
import os
from typing import Any, AsyncGenerator, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from db.database import get_db
from db.models import AssignmentExtraFile, MediaFile
# The phone app reviews rips too: these routes take the web session or a phone's token.
from api.mobile_auth import require_any_auth
from services import contact_sheet, existing_episodes, extra_preview, storage_paths
from services.extras_taxonomy import CATEGORIES, CATEGORY_LABELS, CATEGORY_TO_FOLDER

router = APIRouter(prefix="/api/media/extras", tags=["Extras Review"])


def _row_to_dict(extra: AssignmentExtraFile, media_file: MediaFile) -> dict:
    return {
        "id": extra.id,
        "assignmentId": extra.assignment_id,
        "mediaFileId": extra.media_file_id,
        "category": extra.category,
        "source": extra.source,
        "confirmed": extra.confirmed,
        "createdAt": extra.created_at.isoformat() if extra.created_at else None,
        "fileName": media_file.file_name,
        "filePath": media_file.file_path,
        "fileSize": media_file.file_size,
    }


def _queue_service(req: Request) -> Optional[Any]:
    return getattr(req.app.state, "ingress_queue_service", None)


def _int(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _relative(path: Any) -> Optional[str]:
    """A proposal as a library-relative path with forward slashes (an organized one is absolute)."""
    if not path:
        return None
    text = str(path).replace("\\", "/")
    if text.startswith("/") or (len(text) > 1 and text[1] == ":"):
        return storage_paths.to_library_relative(text) or text
    return text


def _held_to_dict(view: dict) -> dict:
    """A held queue item in the shape the review shows."""
    parsed_info = view.get("parsed_info") or {}
    rip = parsed_info.get("rip") if isinstance(parsed_info.get("rip"), dict) else {}
    best_match = view.get("best_match") or {}
    override = view.get("classification_override") or parsed_info.get("classification_override")
    if rip.get("media_type"):
        is_show = rip.get("media_type") == "show"
    else:
        is_show = parsed_info.get("media_type") == "episode" or str(best_match.get("media_type") or "").lower() in (
            "episode", "series")
    kind = "extra" if override == "special_feature" else "episode"
    category = parsed_info.get("extras_category")
    season = _int(parsed_info.get("season"))
    if season is None:
        season = _int(best_match.get("season"))
    is_episode = kind == "episode"
    scope = None
    if kind == "extra" and is_show:
        scope = parsed_info.get("extras_scope")
        if scope not in ("season", "series"):
            scope = "season" if season is not None else "series"
    tmdb_id = parsed_info.get("tmdb_id") or best_match.get("tmdb_id")
    return {
        "id": view.get("id"),
        "queueItemId": view.get("id"),
        "assignmentId": None,
        "mediaFileId": None,
        "source": "rip",
        "confirmed": False,
        "createdAt": None,
        "kind": kind,
        "mediaType": "show" if is_show else "movie",
        "category": category if kind == "extra" and category in CATEGORIES else None,
        "name": (parsed_info.get("extras_name") or None) if kind == "extra" else None,
        "scope": scope,
        "season": season if (is_show or is_episode) else None,
        "episode": _int(parsed_info.get("episode") if parsed_info.get("episode") is not None
                        else best_match.get("episode")) if is_episode else None,
        "episodeEnd": _int(parsed_info.get("episode_end")) if is_episode else None,
        "episodeTitle": (parsed_info.get("episode_title") or best_match.get("episode_title") or None)
        if is_episode else None,
        "holdReason": parsed_info.get("review_reason") or parsed_info.get("hold_reason") or None,
        "fileName": view.get("file_name"),
        "filePath": view.get("file_path"),
        "fileSize": view.get("file_size"),
        "durationMs": view.get("media_duration_ms"),
        "title": best_match.get("title") or parsed_info.get("title"),
        "year": _int(best_match.get("year") or parsed_info.get("year")),
        "imdbId": best_match.get("imdb_id") or parsed_info.get("imdb_id") or None,
        "tmdbId": str(tmdb_id) if tmdb_id not in (None, "") else None,
        "ripId": rip.get("rip_id"),
        "discId": rip.get("disc_id"),
        "discTitleIndex": rip.get("title_index"),
        "proposedPath": _relative(view.get("proposed_path")),
        "existingCopies": [],
        "hasContactSheet": True,
    }


def _add_existing_copies(rows: List[dict]) -> List[dict]:
    """Fill ``existingCopies`` of each held episode: the files already in the library for it.

    Reads the library folders, so call it in a worker thread.
    """
    listings: Dict[str, List[str]] = {}
    for row in rows:
        if row.get("source") == "rip" and row.get("kind") == "episode":
            row["existingCopies"] = existing_episodes.existing_copies(
                row.get("proposedPath"), row.get("season"), row.get("episode"), row.get("episodeEnd"),
                own_path=row.get("filePath"), listings=listings,
            )
    return rows


@router.get("/categories")
async def list_categories() -> list[str]:
    return CATEGORIES


@router.get("/category-info", dependencies=[Depends(require_any_auth)])
async def list_category_info() -> List[Dict[str, str]]:
    """Each extras type with its label and the Jellyfin folder it is filed in, in review order."""
    return [
        {"category": category, "label": CATEGORY_LABELS[category], "folder": CATEGORY_TO_FOLDER[category]}
        for category in CATEGORIES
    ]


def _held_views(queue_service: Optional[Any]) -> List[dict]:
    return queue_service.held_rip_titles() if queue_service is not None else []


@router.get("/pending")
async def list_pending_extras(req: Request, db: AsyncSession = Depends(get_db)) -> list[dict]:
    """Ripped titles held in the queue (newest rip first, in disc order), then unconfirmed
    AssignmentExtraFile rows, newest first."""
    held = await asyncio.to_thread(
        _add_existing_copies, [_held_to_dict(view) for view in _held_views(_queue_service(req))])
    result = await db.execute(
        select(AssignmentExtraFile, MediaFile)
        .join(MediaFile, AssignmentExtraFile.media_file_id == MediaFile.id)
        .where(AssignmentExtraFile.confirmed.is_(False))
        .order_by(AssignmentExtraFile.created_at.desc())
    )
    return held + [_row_to_dict(extra, media_file) for extra, media_file in result.all()]


def _held_view(req: Request, extra_id: str) -> dict:
    """The queue view of the held title ``extra_id``; 404 when it is not one."""
    view = next((v for v in _held_views(_queue_service(req)) if v.get("id") == extra_id), None)
    if view is None:
        raise HTTPException(status_code=404, detail="Extra not found")
    return view


def _held_file(req: Request, extra_id: str) -> str:
    path = _held_view(req, extra_id).get("file_path") or ""
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="The file is no longer there")
    return path


@router.get("/{extra_id}/contact-sheet", dependencies=[Depends(require_any_auth)])
async def get_contact_sheet(extra_id: str, req: Request) -> FileResponse:
    """A JPEG of twelve evenly spaced frames from a held title (made on first request, then cached)."""
    view = _held_view(req, extra_id)
    duration_ms = view.get("media_duration_ms") or 0
    sheet = await asyncio.to_thread(contact_sheet.build, view.get("file_path") or "", duration_ms / 1000.0)
    if sheet is None:
        raise HTTPException(status_code=422, detail="Could not read frames from this file")
    # The URL names the queue item, and an item id is reused when a later disc
    # delivers a file to the same ingest path: the browser must ask again each
    # time (the ETag of the cached sheet makes that cheap) instead of showing
    # the previous file's frames.
    return FileResponse(sheet, media_type="image/jpeg", headers={"Cache-Control": "private, no-cache"})


@router.get("/{extra_id}/playback-info", dependencies=[Depends(require_any_auth)])
async def get_playback_info(extra_id: str, req: Request) -> dict:
    """The held title's length and audio tracks, so the player can jump anywhere and switch to a commentary."""
    return await asyncio.to_thread(extra_preview.playback_info, _held_file(req, extra_id))


async def _until_disconnected(req: Request, chunks: AsyncGenerator[bytes, None]) -> AsyncGenerator[bytes, None]:
    """``chunks`` until the browser goes away (uvicorn drops writes to a closed connection without an error)."""
    try:
        async for chunk in chunks:
            if await req.is_disconnected():
                break
            yield chunk
    finally:
        await chunks.aclose()


class _ClosingStreamingResponse(StreamingResponse):
    """A StreamingResponse that always closes its body when the response ends.

    Each jump or track change in the player abandons a stream. Starlette then
    stops iterating the body but leaves the generator suspended, so the
    ``finally`` that stops ffmpeg would wait for garbage collection, and the
    abandoned transcode ran on to the end of the file.
    """

    async def __call__(self, scope, receive, send) -> None:  # type: ignore[override]
        try:
            await super().__call__(scope, receive, send)
        finally:
            aclose = getattr(self.body_iterator, "aclose", None)
            if aclose is not None:
                await aclose()


@router.get("/{extra_id}/preview", dependencies=[Depends(require_any_auth)])
async def get_preview(
    extra_id: str,
    req: Request,
    start: float = Query(0.0, ge=0),
    audio: int = Query(0, ge=0, le=63),
) -> StreamingResponse:
    """The held title as a browser-playable MP4 stream from ``start`` seconds, with audio track ``audio``."""
    path = _held_file(req, extra_id)
    return _ClosingStreamingResponse(
        _until_disconnected(req, extra_preview.stream(path, start, audio)),
        media_type="video/mp4",
        # A live transcode: never cached, and never compressed or buffered by a proxy on the way.
        headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"},
    )


class RipReviewUpdate(BaseModel):
    """A change to a held ripped title (all optional). For an AssignmentExtraFile row only
    ``category`` and ``confirmed`` apply."""

    kind: Optional[str] = None          # "extra" | "episode"
    category: Optional[str] = None      # extras type slug
    name: Optional[str] = None          # extra's file name without extension; "" or null: the default
    scope: Optional[str] = None         # shows' extras: "season" | "series"
    season: Optional[int] = None
    episode: Optional[int] = None
    episodeEnd: Optional[int] = None    # last episode of a multi-episode file; null: none
    episodeTitle: Optional[str] = None  # "" or null: none
    confirmed: Optional[bool] = None


def _is_held(queue_service: Optional[Any], item_id: str) -> bool:
    return any(v.get("id") == item_id for v in _held_views(queue_service))


async def _review_held(queue_service: Any, item_id: str, body: RipReviewUpdate) -> Any:
    """Apply ``body`` to a held title; returns the queue item. Raises QueueItemBusy / ValueError."""
    given = body.model_fields_set
    name = body.name
    if "name" in given and name is None:
        name = ""  # an explicit null goes back to the default name
    episode_title = body.episodeTitle
    if "episodeTitle" in given and episode_title is None:
        episode_title = ""
    return await queue_service.update_rip_review(
        item_id,
        kind=body.kind,
        category=body.category,
        name=name,
        scope=body.scope,
        season=body.season,
        episode=body.episode,
        episode_end=body.episodeEnd,
        episode_title=episode_title,
        confirmed=bool(body.confirmed),
        episode_end_given="episodeEnd" in given,
    )


def _held_result(queue_service: Any, item: Any, confirmed: bool) -> dict:
    view = queue_service._item_view(item)
    return {
        **_held_to_dict(view),
        "confirmed": confirmed,
        "queueStatus": view.get("status"),
        "error": view.get("last_error"),
    }


async def _update_held_extra(queue_service: Any, extra_id: str, body: RipReviewUpdate) -> Optional[dict]:
    """Apply a review update to a held queue item; None when ``extra_id`` is not one."""
    from services.ingress_queue_service import QueueItemBusy

    if queue_service is None or not _is_held(queue_service, extra_id):
        return None
    confirmed = bool(body.confirmed)
    try:
        item = await _review_held(queue_service, extra_id, body)
    except QueueItemBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if item is None:
        return None
    if confirmed:
        # The same accept a person gives in Queue & Review: files the item under its proposed path.
        try:
            item = await queue_service.mark_complete(extra_id, manual_action=True) or item
        except QueueItemBusy as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    result = _held_result(queue_service, item, confirmed)
    if not confirmed:
        await asyncio.to_thread(_add_existing_copies, [result])
    return result


@router.patch("/{extra_id}", dependencies=[Depends(require_any_auth)])
async def update_extra(
    extra_id: str, body: RipReviewUpdate, req: Request, db: AsyncSession = Depends(get_db)
) -> dict:
    """
    Change a pending title and/or confirm it.

    For a ripped title held in the queue: make it an extra or an episode, set
    the extra's type, name and (shows) season or series level, or the
    episode's numbers and title; with ``confirmed`` it is then filed at its
    proposed path. For an AssignmentExtraFile row (``category`` / ``confirmed``
    only), confirming is what allows file_organization_service to move the
    file — see _get_source_files's `AssignmentExtraFile.confirmed.is_(True)`
    filter.
    """
    held = await _update_held_extra(_queue_service(req), extra_id, body)
    if held is not None:
        return held

    result = await db.execute(select(AssignmentExtraFile).where(AssignmentExtraFile.id == extra_id))
    extra = result.scalar_one_or_none()
    if extra is None:
        raise HTTPException(status_code=404, detail="Extra not found")

    given = body.model_fields_set
    if "category" in given:
        category = body.category
        if category is not None and category not in CATEGORIES:
            raise HTTPException(status_code=400, detail=f"Unknown category: {category}")
        extra.category = category
        extra.source = "manual"

    if "confirmed" in given:
        if body.confirmed and not extra.category:
            raise HTTPException(status_code=400, detail="Cannot confirm an extra with no category set")
        extra.confirmed = bool(body.confirmed)

    await db.commit()
    await db.refresh(extra)

    media_file_result = await db.execute(select(MediaFile).where(MediaFile.id == extra.media_file_id))
    media_file = media_file_result.scalar_one_or_none()
    return _row_to_dict(extra, media_file) if media_file else {"id": extra.id, "confirmed": extra.confirmed}


class ConfirmRequest(BaseModel):
    ids: List[str]


@router.post("/confirm", dependencies=[Depends(require_any_auth)])
async def confirm_held(body: ConfirmRequest, req: Request) -> Dict[str, Any]:
    """Confirm each held title as it stands and file it, one at a time in list order.

    A title that cannot be confirmed (an extra without a type, an episode
    without a number, one busy or no longer waiting) is reported with
    ``ok: false`` and the rest go on.
    """
    from services.ingress_queue_service import QUEUE_COMPLETED, QueueItemBusy

    queue_service = _queue_service(req)
    results: List[Dict[str, Any]] = []
    for item_id in body.ids:
        outcome: Dict[str, Any] = {"id": item_id, "ok": False, "queueStatus": None, "error": None, "proposedPath": None}
        results.append(outcome)
        if queue_service is None or not _is_held(queue_service, item_id):
            current = queue_service.get_item(item_id) if queue_service is not None else None
            outcome["queueStatus"] = (current or {}).get("status")
            outcome["error"] = "Not waiting in review"
            continue
        try:
            item = await queue_service.update_rip_review(item_id, confirmed=True)
            if item is not None:
                item = await queue_service.mark_complete(item_id, manual_action=True) or item
        except (QueueItemBusy, ValueError) as exc:
            current = queue_service.get_item(item_id) or {}
            outcome["queueStatus"] = current.get("status")
            outcome["proposedPath"] = _relative(current.get("proposed_path"))
            outcome["error"] = str(exc)
            continue
        if item is None:
            outcome["error"] = "Not found"
            continue
        view = queue_service._item_view(item)
        outcome["queueStatus"] = view.get("status")
        outcome["proposedPath"] = _relative(view.get("proposed_path"))
        outcome["ok"] = view.get("status") == QUEUE_COMPLETED
        outcome["error"] = None if outcome["ok"] else (view.get("last_error") or "The file was not filed")
    return {"results": results}
