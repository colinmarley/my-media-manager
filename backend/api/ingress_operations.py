"""Ingress automation API router.

Provides endpoints for controlling the file watcher and processing queue used
by the automated encoded-media ingress pipeline.
"""

import asyncio
import time
from typing import Any, Dict, List, Optional
import os
import threading
import requests

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from config.settings import settings
from db.database import get_db
from db.models import MediaAssignment, MediaFile, Movie, Series
from services.ingest_operations import IngestUndoService, OperationLog, UndoError
from services import media_file_index, storage_paths
from services.ingress_queue_service import QueueItemBusy
from services.ingress_triage_service import (
    QUEUE_GROUP_BY,
    QUEUE_GROUP_MEDIA_TYPES,
    IngressTriageService,
    TriageQueryError,
)
from services.metadata_enrichment_service import metadata_enrichment_service
from utils.exceptions import ScanOperationError
from utils.logging import logger

router = APIRouter()


class StartWatcherRequest(BaseModel):
    ingressPaths: List[str] = Field(default_factory=list)
    usePolling: Optional[bool] = None
    recursive: Optional[bool] = None
    processExistingFiles: bool = False


class QueueRetryRequest(BaseModel):
    itemId: str


class QueueCloseMovedRequest(BaseModel):
    dryRun: bool = Field(default=True, description="report what would be closed without changing anything")


class QueueFailRequest(BaseModel):
    itemId: str
    reason: str


class QueueClassificationUpdateRequest(BaseModel):
    itemId: str
    classification: str = Field(default="auto")


class QueueBulkRequest(BaseModel):
    action: str = Field(..., description="accept | ignore | retry | classify")
    itemIds: Optional[List[str]] = Field(default=None, max_length=500)
    group: Optional[Dict[str, Any]] = Field(
        default=None,
        description="group selector: media_type/ingress_path/title, plus source_folder for groupBy=source_folder",
    )
    statuses: Optional[List[str]] = Field(default=None, description="status filter applied to a group selector")
    classification: Optional[str] = Field(default=None)
    excludeItemIds: Optional[List[str]] = Field(default=None, max_length=500)
    # issue #36 spells the selector the way GET /queue/groups returns it (`group_key` + `status` +
    # `group_by`); #34's `group` / `statuses` keep working. The selector itself already carries
    # title or source_folder, so group_by only records which listing the row came from.
    group_key: Optional[Dict[str, Any]] = Field(default=None, description="alias of group")
    status: Optional[List[str]] = Field(default=None, description="alias of statuses")
    group_by: Optional[str] = Field(default=None, description="parsed_title | source_folder")
    min_confidence: Optional[float] = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="accept only items whose Jev answer reaches this confidence; never below "
                    "MEDIA_LIBRARY_INGEST_AI_MIN_CONFIDENCE",
    )


class QueueAIClassifyRequest(BaseModel):
    itemId: str


class ProcessPendingRequest(BaseModel):
    maxItems: int = Field(default=25, ge=1, le=500)


class UpdateConfigRequest(BaseModel):
    autoAssignThreshold: Optional[int] = Field(default=None, ge=0, le=100)
    autoOrganizeEnabled: Optional[bool] = None
    autoProcessEnabled: Optional[bool] = None
    defaultIngressPaths: Optional[List[str]] = None
    jellyfinDestBase: Optional[str] = None
    defaultMetadataSource: Optional[str] = None
    fileStabilityWaitSeconds: Optional[int] = Field(default=None, ge=1)
    debounceSeconds: Optional[int] = Field(default=None, ge=0)
    autoProcessIntervalSeconds: Optional[int] = Field(default=None, ge=1)


class AddFilesRequest(BaseModel):
    filePaths: List[str]
    priority: int = Field(default=5, ge=1, le=10)


class QueueManualAssignRequest(BaseModel):
    itemId: str
    mediaType: str = Field(default="movie")
    title: str
    year: Optional[int] = None
    source: str = Field(default="manual")
    imdbId: Optional[str] = None
    mediaId: Optional[str] = None
    legacyMediaId: Optional[str] = None
    rawData: Optional[Dict[str, Any]] = None
    posterUrl: Optional[str] = None
    season: Optional[int] = None
    episode: Optional[int] = None
    # Last episode of a multi-episode file (S01E11-E12 -> 12). Sent as null to
    # say the file is a single episode; left out, the end read from the file
    # name is kept.
    episodeEnd: Optional[int] = None
    unknownEpisode: bool = False
    organizeNow: bool = False


def _requested_episode_end(payload: QueueManualAssignRequest) -> Optional[int]:
    """The last episode the request asks for, or None for a single episode."""
    episode_end = None if payload.unknownEpisode else payload.episodeEnd
    if episode_end is None:
        return None
    if payload.episode is None:
        raise HTTPException(status_code=422, detail="A last episode needs a first episode.")
    if episode_end < payload.episode:
        raise HTTPException(status_code=422, detail="The last episode of a range cannot be before the first.")
    return episode_end if episode_end > payload.episode else None


class QueueResetToEncodedRequest(BaseModel):
    itemId: str


class QueueUndoRequest(BaseModel):
    itemId: str


def _busy_conflict(exc: Exception) -> HTTPException:
    """409 for an action on a queue item another action holds (QueueItemBusy)."""
    return HTTPException(status_code=409, detail={
        "type": "ConflictError",
        "message": str(exc),
        "code": "QUEUE_ITEM_BUSY",
    })


def _raw_has_poster(raw_data: Dict[str, Any]) -> bool:
    """Return True when raw metadata includes a usable poster URL."""
    return metadata_enrichment_service.has_poster(raw_data)


def _raw_has_omdb_details(raw_data: Dict[str, Any]) -> bool:
    """Return True when raw metadata appears to contain full OMDB fields."""
    return metadata_enrichment_service.has_omdb_details(raw_data)


def _fetch_omdb_metadata(imdb_id: Optional[str], title: str, year: Optional[int]) -> Optional[Dict[str, Any]]:
    """Fetch full OMDB payload for manual assignment enrichment."""
    return metadata_enrichment_service.fetch_omdb_metadata(imdb_id, title, year)


def _build_reset_move_pairs(operations: Optional[List[Dict[str, Any]]]) -> List[Dict[str, str]]:
    """Extract source/destination move pairs from a MediaAssignment's `operations` JSONB column."""
    move_pairs: List[Dict[str, str]] = []
    for op in operations or []:
        destination = op.get("destination")
        source = op.get("source")
        if destination and source:
            move_pairs.append({"from": destination, "to": source})

    return move_pairs


def _apply_reset_move_pairs(
    file_manager: Any,
    move_pairs: List[Dict[str, str]],
) -> Dict[str, Any]:
    """Move files from organized destinations back to encoded source locations."""
    reset_results: List[Dict[str, Any]] = []
    failures: List[str] = []

    for pair in move_pairs:
        source_path = pair["from"]
        destination_path = pair["to"]
        try:
            if not os.path.exists(source_path):
                failures.append(f"Missing organized file: {source_path}")
                reset_results.append({
                    "source": source_path,
                    "destination": destination_path,
                    "success": False,
                    "error": "Organized file not found",
                })
                continue

            file_manager.move_file(source_path, destination_path, merge_contents=False)
            reset_results.append({
                "source": source_path,
                "destination": destination_path,
                "success": True,
            })
        except Exception as exc:
            failures.append(str(exc))
            reset_results.append({
                "source": source_path,
                "destination": destination_path,
                "success": False,
                "error": str(exc),
            })

    return {
        "move_pairs": move_pairs,
        "reset_results": reset_results,
        "failures": failures,
    }


async def _relocate_reset_files(db: AsyncSession, reset_results: List[Dict[str, Any]]) -> None:
    """Move the rows of files reset back to ingest to their encoded paths.

    Best effort: the files are already back, a DB failure must not undo or
    fail the reset (the inventory scan reconciles the rows later).
    """
    unlinked_series = set()
    for result in reset_results:
        if not result.get("success"):
            continue
        try:
            async with media_file_index.savepoint(db):
                row = await media_file_index.relocate(db, result["source"], result["destination"])
                if row is not None:
                    if row.series_id:
                        unlinked_series.add(row.series_id)
                    media_file_index.clear_title_links(row)
        except Exception as exc:  # pylint: disable=broad-except
            logger.warning(
                "Could not relocate media_files row after reset",
                source=result.get("source"),
                destination=result.get("destination"),
                error=str(exc),
            )
    if unlinked_series:
        # Stored episode file flags; best effort, never raises.
        from services import episode_sync
        await episode_sync.refresh_series_files(db, unlinked_series)


def _queue_existing_files_background(
    watcher_service: Any,
    queue_service: Any,
    ingress_paths: List[str],
    recursive: bool,
) -> None:
    """Queue existing files without blocking the API request/response cycle."""
    supported_extensions = {
        ext.lower() for ext in getattr(watcher_service, "supported_extensions", set())
    }

    watcher_service.begin_initial_queue_scan()
    try:
        for ingress_path in ingress_paths:
            if not os.path.isdir(ingress_path):
                continue

            if recursive:
                for root, _, files in os.walk(ingress_path):
                    for name in files:
                        ext = os.path.splitext(name)[1].lower()
                        if supported_extensions and ext not in supported_extensions:
                            continue

                        file_path = os.path.join(root, name)
                        try:
                            item = queue_service.add_manual_file(file_path, ingress_path=ingress_path)
                            watcher_service.update_initial_queue_scan(
                                scanned_increment=1,
                                queued_increment=1 if item else 0,
                                last_file=file_path,
                            )
                        except Exception as exc:
                            watcher_service.update_initial_queue_scan(
                                scanned_increment=1,
                                last_file=file_path,
                                last_error=str(exc),
                            )
                            logger.warning(
                                "Failed to queue existing ingress file",
                                file_path=file_path,
                                error=str(exc),
                            )
            else:
                for name in os.listdir(ingress_path):
                    file_path = os.path.join(ingress_path, name)
                    if not os.path.isfile(file_path):
                        continue

                    ext = os.path.splitext(name)[1].lower()
                    if supported_extensions and ext not in supported_extensions:
                        continue

                    try:
                        item = queue_service.add_manual_file(file_path, ingress_path=ingress_path)
                        watcher_service.update_initial_queue_scan(
                            scanned_increment=1,
                            queued_increment=1 if item else 0,
                            last_file=file_path,
                        )
                    except Exception as exc:
                        watcher_service.update_initial_queue_scan(
                            scanned_increment=1,
                            last_file=file_path,
                            last_error=str(exc),
                        )
                        logger.warning(
                            "Failed to queue existing ingress file",
                            file_path=file_path,
                            error=str(exc),
                        )

        watcher_service.finish_initial_queue_scan()
    except Exception as exc:
        logger.error("Background queueing of existing ingress files failed", error=str(exc))
        watcher_service.finish_initial_queue_scan(error=str(exc))


@router.post("/watcher/start")
async def start_ingress_watcher(
    payload: StartWatcherRequest,
    req: Request,
    db: AsyncSession = Depends(get_db),
):
    """Start monitoring ingress paths for new encoded files. Remembered across restarts."""
    watcher_service = req.app.state.file_watcher_service
    queue_service = req.app.state.ingress_queue_service

    try:
        ingress_paths = payload.ingressPaths or storage_paths.ingest_roots()
        recursive = (
            payload.recursive
            if payload.recursive is not None
            else settings.ingress_watch_recursive
        )

        status = watcher_service.start_watching(
            ingress_paths=ingress_paths,
            use_polling=payload.usePolling,
            recursive=payload.recursive,
        )
        req.app.state._watcher_should_run = True
        req.app.state._watcher_paths = ingress_paths

        if payload.processExistingFiles:
            background_thread = threading.Thread(
                target=_queue_existing_files_background,
                kwargs={
                    "watcher_service": watcher_service,
                    "queue_service": queue_service,
                    "ingress_paths": ingress_paths,
                    "recursive": recursive,
                },
                name="ingress-existing-file-queue",
                daemon=True,
            )
            background_thread.start()
            status = watcher_service.get_status()

        status["process_existing_started"] = payload.processExistingFiles
        status["state_saved"] = await _remember_watcher_enabled(req, db, True)
        status["processing"] = processing_state(req.app.state)
        return {
            "success": True,
            "data": status,
            "timestamp": str(int(time.time())),
        }
    except ScanOperationError as exc:
        raise HTTPException(status_code=400, detail={
            "type": "ScanOperationError",
            "message": str(exc),
            "code": "WATCHER_START_FAILED",
        })
    except Exception as exc:
        logger.error("Failed to start ingress watcher", error=str(exc))
        raise HTTPException(status_code=500, detail={
            "type": "InternalServerError",
            "message": "Failed to start ingress watcher",
            "code": "INTERNAL_ERROR",
        })


@router.post("/watcher/stop")
async def stop_ingress_watcher(req: Request, db: AsyncSession = Depends(get_db)):
    """Stop the ingress watcher and keep any already queued items. Remembered across restarts.

    New files are no longer detected, and automatic matching and filing of the queued items
    pauses until the watcher is started again (``processing`` in the response and in
    GET /queue/status says so). Manual actions and "process pending" keep working.
    """
    watcher_service = req.app.state.file_watcher_service

    try:
        status = watcher_service.stop_watching()
        req.app.state._watcher_should_run = False
        status["state_saved"] = await _remember_watcher_enabled(req, db, False)
        status["processing"] = processing_state(req.app.state)
        return {
            "success": True,
            "data": status,
            "timestamp": str(int(time.time())),
        }
    except Exception as exc:
        logger.error("Failed to stop ingress watcher", error=str(exc))
        raise HTTPException(status_code=500, detail={
            "type": "InternalServerError",
            "message": "Failed to stop ingress watcher",
            "code": "INTERNAL_ERROR",
        })


@router.get("/watcher/status")
async def get_ingress_watcher_status(req: Request):
    watcher_service = req.app.state.file_watcher_service
    status = watcher_service.get_status()
    status["processing"] = processing_state(req.app.state)
    return {
        "success": True,
        "data": status,
        "timestamp": str(int(time.time())),
    }


@router.get("/queue/status")
async def get_ingress_queue_status(req: Request):
    queue_service = req.app.state.ingress_queue_service
    status = queue_service.get_queue_status()
    # Whether queued items are being matched and filed automatically right now (and why not).
    status["processing"] = processing_state(req.app.state)
    return {
        "success": True,
        "data": status,
        "timestamp": str(int(time.time())),
    }


@router.get("/queue/items")
async def get_ingress_queue_items(
    req: Request,
    status: Optional[str] = Query(default=None),
):
    queue_service = req.app.state.ingress_queue_service
    return {
        "success": True,
        "data": {
            "items": queue_service.get_queue_items(status=status),
            "statusFilter": status,
        },
        "timestamp": str(int(time.time())),
    }


def _csv_query_param(value: Optional[str]) -> Optional[List[str]]:
    parts = [part.strip() for part in (value or "").split(",") if part.strip()]
    return parts or None


def _ingress_triage_service(req: Request) -> IngressTriageService:
    triage_service = getattr(req.app.state, "ingress_triage_service", None)
    if triage_service is None:
        triage_service = IngressTriageService(req.app.state.ingress_queue_service)
        req.app.state.ingress_triage_service = triage_service
    return triage_service


@router.get("/queue/groups")
async def get_ingress_queue_groups(
    req: Request,
    status: Optional[str] = Query(default=None, description="comma-separated queue statuses"),
    mediaType: Optional[str] = Query(default=None, description="comma-separated " + "/".join(QUEUE_GROUP_MEDIA_TYPES)),
    ingressPath: Optional[str] = Query(default=None, description="comma-separated ingress paths"),
    search: Optional[str] = Query(default=None, description="alias of q"),
    q: Optional[str] = Query(default=None, description="matches file_name and parsed_info->>'title'"),
    limit: int = Query(default=25, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    previewSize: int = Query(default=5, ge=0, le=10),
    groupBy: str = Query(default="parsed_title", description=" | ".join(QUEUE_GROUP_BY)),
    group_by: Optional[str] = Query(default=None, description="alias of groupBy"),
):
    triage_service = _ingress_triage_service(req)
    try:
        data = await triage_service.get_queue_groups(
            statuses=_csv_query_param(status),
            media_types=_csv_query_param(mediaType),
            ingress_paths=_csv_query_param(ingressPath),
            search=q or search,
            limit=limit,
            offset=offset,
            preview_size=previewSize,
            group_by=group_by or groupBy,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={
            "type": "ValidationError",
            "message": str(exc),
            "code": "INVALID_GROUP_BY",
        })
    except TriageQueryError:
        raise _triage_unavailable()

    return {
        "success": True,
        "data": data,
        "timestamp": str(int(time.time())),
    }


def _triage_unavailable() -> HTTPException:
    """The queue table couldn't be read: say so rather than answer with an empty listing."""
    return HTTPException(status_code=503, detail={
        "type": "ServiceUnavailable",
        "message": "The ingress queue database could not be queried",
        "code": "TRIAGE_QUERY_FAILED",
    })


@router.post("/queue/bulk")
async def bulk_ingress_queue_action(payload: QueueBulkRequest, req: Request):
    triage_service = _ingress_triage_service(req)
    try:
        result = await triage_service.bulk_action(
            action=payload.action,
            item_ids=payload.itemIds,
            group=payload.group or payload.group_key,
            statuses=payload.statuses or payload.status,
            classification=payload.classification,
            exclude_item_ids=payload.excludeItemIds,
            min_confidence=payload.min_confidence,
        )
    except TriageQueryError:
        raise _triage_unavailable()
    if result.get("error"):
        raise HTTPException(status_code=400, detail={
            "type": "ValidationError",
            "message": result["error"],
            "code": "INVALID_BULK_REQUEST",
        })

    return {
        "success": True,
        "data": result,
        "timestamp": str(int(time.time())),
    }


@router.post("/queue/ai-classify")
async def ai_classify_ingress_item(payload: QueueAIClassifyRequest, req: Request):
    """Run the Jev decision model on this item's folder now, whatever the configured mode.

    The model itself lives on feat/jev-ingest-decisions (`services/ingest_ai_classifier.py`); this route
    only reaches through the queue service for it, so the triage "Re-classify with Jev" button talks to a
    stable contract. A backend built without that classifier answers 503 instead of guessing at labels
    here — issue #36 is explicit that there is only ever one classifier.
    """
    queue_service = req.app.state.ingress_queue_service
    classifier = getattr(queue_service, "ai_classifier", None)
    refresh = getattr(queue_service, "refresh_ai_classification", None)
    if classifier is None or refresh is None:
        raise HTTPException(status_code=503, detail={
            "type": "ServiceUnavailable",
            "message": "AI classification is not configured (set MEDIA_LIBRARY_INGEST_AI_MODE to shadow or assist)",
            "code": "INGEST_AI_NOT_CONFIGURED",
        })
    # After a restart the queue only holds what has been opened since, so load the row first.
    item = await queue_service.hydrate_item(payload.itemId) if hasattr(queue_service, "hydrate_item") else None
    if item is None and payload.itemId not in queue_service.items_by_id:
        raise HTTPException(status_code=404, detail={
            "type": "NotFoundError",
            "message": f"Queue item {payload.itemId} not found",
            "code": "QUEUE_ITEM_NOT_FOUND",
        })
    best_match = (item or {}).get("best_match") if isinstance(item, dict) else None
    classifies = getattr(queue_service, "ai_classifies", None)
    if isinstance(best_match, dict) and best_match and classifies is not None and not classifies(best_match):
        raise HTTPException(status_code=422, detail={
            "type": "ValidationError",
            "message": "Jev labels movie folders (feature, other cut, bonus); episodes are numbered from "
                       "their file names, so there is nothing to classify here",
            "code": "INGEST_AI_NOT_APPLICABLE",
        })

    classifications = await refresh(payload.itemId)
    return {
        "success": bool(classifications),
        "data": {
            "mode": getattr(classifier, "mode", "off"),
            "classifications": classifications or [],
        },
        "timestamp": str(int(time.time())),
    }


@router.post("/queue/process-pending")
async def process_pending_ingress_items(payload: ProcessPendingRequest, req: Request):
    queue_service = req.app.state.ingress_queue_service
    processed_items = await queue_service.process_pending_items(max_items=payload.maxItems)

    return {
        "success": True,
        "data": {
            "processedCount": len(processed_items),
            "items": processed_items,
        },
        "timestamp": str(int(time.time())),
    }


@router.post("/queue/retry")
async def retry_ingress_item(payload: QueueRetryRequest, req: Request):
    queue_service = req.app.state.ingress_queue_service

    try:
        queue_item = await queue_service.retry_item(payload.itemId)
    except QueueItemBusy as exc:
        raise _busy_conflict(exc)
    if queue_item is None:
        raise HTTPException(status_code=404, detail={
            "type": "NotFoundError",
            "message": f"Queue item not found: {payload.itemId}",
            "code": "QUEUE_ITEM_NOT_FOUND",
        })

    return {
        "success": True,
        "data": queue_item.to_dict(),
        "timestamp": str(int(time.time())),
    }


@router.post("/queue/close-moved")
async def close_moved_ingress_items(payload: QueueCloseMovedRequest, req: Request):
    """Close open rows whose file is gone from ingest and already in the library (same size and extension)."""
    queue_service = req.app.state.ingress_queue_service
    summary = await queue_service.close_moved_items(dry_run=payload.dryRun)
    return {
        "success": True,
        "data": summary,
        "timestamp": str(int(time.time())),
    }


@router.post("/queue/mark-complete")
async def mark_ingress_item_complete(payload: QueueRetryRequest, req: Request):
    queue_service = req.app.state.ingress_queue_service

    try:
        queue_item = await queue_service.mark_complete(payload.itemId, manual_action=True)
    except QueueItemBusy as exc:
        raise HTTPException(status_code=409, detail={
            "type": "ConflictError",
            "message": str(exc),
            "code": "QUEUE_ITEM_BUSY",
        })
    if queue_item is None:
        raise HTTPException(status_code=404, detail={
            "type": "NotFoundError",
            "message": f"Queue item not found: {payload.itemId}",
            "code": "QUEUE_ITEM_NOT_FOUND",
        })

    return {
        "success": True,
        "data": queue_item.to_dict(),
        "timestamp": str(int(time.time())),
    }


@router.post("/queue/dismiss")
async def dismiss_ingress_item(payload: QueueRetryRequest, req: Request):
    """Set a queue item aside (status ``dismissed``). Retry brings it back."""
    queue_service = req.app.state.ingress_queue_service

    try:
        queue_item = await queue_service.dismiss_item(payload.itemId)
    except QueueItemBusy as exc:
        raise HTTPException(status_code=409, detail={
            "type": "ConflictError",
            "message": str(exc),
            "code": "QUEUE_ITEM_BUSY",
        })
    if queue_item is None:
        raise HTTPException(status_code=404, detail={
            "type": "NotFoundError",
            "message": f"Queue item not found: {payload.itemId}",
            "code": "QUEUE_ITEM_NOT_FOUND",
        })

    return {
        "success": True,
        "data": queue_item.to_dict(),
        "timestamp": str(int(time.time())),
    }


@router.get("/queue/missing")
async def list_missing_ingress_items(req: Request, limit: int = Query(default=200, ge=0, le=1000)):
    """Open rows whose file is no longer in the ingest folder (as of the last check)."""
    queue_service = req.app.state.ingress_queue_service
    return {
        "success": True,
        "data": await queue_service.list_missing_items(limit=limit),
        "timestamp": str(int(time.time())),
    }


@router.post("/queue/missing/check")
async def check_missing_ingress_items(
    req: Request,
    close_moved: bool = Query(default=True, alias="closeMoved"),
):
    """Check every open row against the disk now.

    With ``closeMoved`` (the default) rows whose file is already in the library are closed
    too; that walks the library, so the quick check a page runs on opening turns it off.
    """
    queue_service = req.app.state.ingress_queue_service
    summary = await queue_service.sweep_missing_files()
    summary["closed_in_library"] = 0
    if close_moved:
        moved = await queue_service.close_moved_items()
        summary["closed_in_library"] = moved.get("closed", 0)
    summary["missing"] = (await queue_service.list_missing_items(limit=0))["total"]
    return {
        "success": True,
        "data": summary,
        "timestamp": str(int(time.time())),
    }


@router.post("/queue/missing/clear")
async def clear_missing_ingress_items(req: Request):
    """Close every open row whose file is gone. No file is touched."""
    queue_service = req.app.state.ingress_queue_service
    return {
        "success": True,
        "data": await queue_service.clear_missing_items(),
        "timestamp": str(int(time.time())),
    }


@router.post("/queue/mark-failed")
async def mark_ingress_item_failed(payload: QueueFailRequest, req: Request):
    queue_service = req.app.state.ingress_queue_service

    try:
        queue_item = await queue_service.mark_failed(payload.itemId, payload.reason)
    except QueueItemBusy as exc:
        raise _busy_conflict(exc)
    if queue_item is None:
        raise HTTPException(status_code=404, detail={
            "type": "NotFoundError",
            "message": f"Queue item not found: {payload.itemId}",
            "code": "QUEUE_ITEM_NOT_FOUND",
        })

    return {
        "success": True,
        "data": queue_item.to_dict(),
        "timestamp": str(int(time.time())),
    }


@router.post("/queue/update-classification")
async def update_ingress_item_classification(payload: QueueClassificationUpdateRequest, req: Request):
    queue_service = req.app.state.ingress_queue_service

    try:
        queue_item = await queue_service.update_classification(payload.itemId, payload.classification)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={
            "type": "ValidationError",
            "message": str(exc),
            "code": "INVALID_CLASSIFICATION_OVERRIDE",
        })

    if queue_item is None:
        raise HTTPException(status_code=404, detail={
            "type": "NotFoundError",
            "message": f"Queue item not found: {payload.itemId}",
            "code": "QUEUE_ITEM_NOT_FOUND",
        })

    return {
        "success": True,
        "data": queue_item.to_dict(),
        "timestamp": str(int(time.time())),
    }


@router.get("/queue/ai-report")
async def get_ingress_ai_report(req: Request):
    """How often the AI had already proposed the label a reviewer corrected to."""
    queue_service = req.app.state.ingress_queue_service
    report = await queue_service.get_ai_agreement_report()
    report["mode"] = queue_service.ai_classifier.mode if queue_service.ai_classifier else "off"
    return {
        "success": True,
        "data": report,
        "timestamp": str(int(time.time())),
    }


@router.post("/queue/content-verify")
async def content_verify_ingress_item(payload: QueueAIClassifyRequest, req: Request):
    """Check this item's proposed match against the file itself now, whatever the configured mode.

    Reads frames and, for episodes, dialogue; takes one to three minutes. The result is stored at
    parsed_info["content_verification"] and returned. Nothing else about the item changes.
    """
    queue_service = req.app.state.ingress_queue_service
    refresh = getattr(queue_service, "refresh_content_verification", None)
    if getattr(queue_service, "content_verifier", None) is None or refresh is None:
        raise HTTPException(status_code=503, detail={
            "type": "ServiceUnavailable",
            "message": "Content verification is not available on this backend",
            "code": "CONTENT_VERIFY_NOT_CONFIGURED",
        })
    item = await queue_service.hydrate_item(payload.itemId)
    if item is None:
        raise HTTPException(status_code=404, detail={
            "type": "NotFoundError",
            "message": f"Queue item {payload.itemId} not found",
            "code": "QUEUE_ITEM_NOT_FOUND",
        })
    result = await refresh(payload.itemId)
    if result is None:
        raise HTTPException(status_code=422, detail={
            "type": "ValidationError",
            "message": "The file could not be checked: it is missing, not a video, or the vision model "
                       "did not answer. The item's history has the reason.",
            "code": "CONTENT_VERIFY_FAILED",
        })
    return {
        "success": True,
        "data": {"mode": queue_service.content_verifier.mode, "verification": result},
        "timestamp": str(int(time.time())),
    }


@router.get("/queue/content-verify-report")
async def get_content_verify_report(req: Request):
    """Content verification verdicts so far, against what reviewers later decided."""
    queue_service = req.app.state.ingress_queue_service
    report = await queue_service.get_content_verify_report()
    verifier = getattr(queue_service, "content_verifier", None)
    report["mode"] = verifier.mode if verifier else "off"
    return {
        "success": True,
        "data": report,
        "timestamp": str(int(time.time())),
    }


@router.post("/queue/manual-assign")
async def manual_assign_ingress_item(
    payload: QueueManualAssignRequest,
    req: Request,
    db: AsyncSession = Depends(get_db),
):
    """Manually assign an ingress queue item to explicit media and optional S/E mapping."""
    queue_service = req.app.state.ingress_queue_service

    raw_data: Dict[str, Any] = dict(payload.rawData or {})
    if payload.source == "catalog" and payload.mediaId:
        model = Series if payload.mediaType in ("episode", "series") else Movie
        result = await db.execute(select(model).where(model.id == payload.mediaId).limit(1))
        row = result.scalar_one_or_none()
        if row is not None:
            catalog_raw = dict(row.raw_data or {})
            if catalog_raw:
                # Prefer richer catalog metadata for manual assignment so downstream
                # organization can preserve poster and external metadata.
                raw_data = catalog_raw

            if payload.imdbId is None:
                payload.imdbId = getattr(row, "imdb_id", None)

    if payload.source == "omdb" and not raw_data:
        raw_data = {
            "Title": payload.title,
            "Year": str(payload.year) if payload.year is not None else "",
            "imdbID": payload.imdbId,
            "Poster": payload.posterUrl,
            "Type": "series" if payload.mediaType in ("episode", "series") else "movie",
        }

    # Blocking OMDb/TMDB requests: in a worker thread, not on the event loop.
    raw_data = await asyncio.to_thread(
        metadata_enrichment_service.enrich_payload,
        source=payload.source,
        media_type=payload.mediaType,
        title=payload.title,
        year=payload.year,
        imdb_id=payload.imdbId,
        tmdb_id=payload.mediaId if payload.source == "tmdb" else None,
        raw_data=raw_data,
    )

    enriched_external_ids = raw_data.get("externalIds") if isinstance(raw_data.get("externalIds"), dict) else {}
    canonical_title = (
        raw_data.get("title")
        or (raw_data.get("omdbData") or {}).get("Title")
        or (raw_data.get("tmdbData") or {}).get("title")
        or (raw_data.get("tmdbData") or {}).get("name")
        or payload.title
    )
    canonical_year = raw_data.get("year") if isinstance(raw_data.get("year"), int) else payload.year
    canonical_imdb_id = payload.imdbId or enriched_external_ids.get("imdbId")

    match_payload = {
        "source": payload.source,
        "title": canonical_title,
        "year": canonical_year,
        "media_type": payload.mediaType,
        "imdb_id": canonical_imdb_id,
        "media_id": payload.mediaId,
        "legacy_media_id": payload.legacyMediaId,
        "season": None if payload.unknownEpisode else payload.season,
        "episode": None if payload.unknownEpisode else payload.episode,
        "unknown_episode": payload.unknownEpisode,
        "raw_data": raw_data,
    }
    if "episodeEnd" in payload.model_fields_set:
        match_payload["episode_end"] = _requested_episode_end(payload)

    try:
        queue_item = await queue_service.manual_assign_item(
            payload.itemId,
            match_payload,
            organize_now=payload.organizeNow,
            manual_action=True,
        )
    except QueueItemBusy as exc:
        raise _busy_conflict(exc)
    if queue_item is None:
        raise HTTPException(status_code=404, detail={
            "type": "NotFoundError",
            "message": f"Queue item not found: {payload.itemId}",
            "code": "QUEUE_ITEM_NOT_FOUND",
        })

    return {
        "success": True,
        "data": queue_item.to_dict(),
        "timestamp": str(int(time.time())),
    }


@router.post("/queue/reset-to-encoded")
async def reset_ingress_item_to_encoded(
    payload: QueueResetToEncodedRequest,
    req: Request,
    db: AsyncSession = Depends(get_db),
):
    """Move organized files for a queue item back to encoded source paths for retesting."""
    queue_service = req.app.state.ingress_queue_service
    file_manager = req.app.state.file_manager

    with queue_service.lock:
        queue_item = queue_service.items_by_id.get(payload.itemId)
        if queue_item is None:
            raise HTTPException(status_code=404, detail={
                "type": "NotFoundError",
                "message": f"Queue item not found: {payload.itemId}",
                "code": "QUEUE_ITEM_NOT_FOUND",
            })

    if not queue_item.assignment_id:
        raise HTTPException(status_code=400, detail={
            "type": "ValidationError",
            "message": "Queue item has no assignment to reset",
            "code": "ASSIGNMENT_NOT_FOUND",
        })

    assignment = await db.get(MediaAssignment, queue_item.assignment_id)
    if assignment is None:
        raise HTTPException(status_code=404, detail={
            "type": "NotFoundError",
            "message": f"Assignment not found: {queue_item.assignment_id}",
            "code": "ASSIGNMENT_NOT_FOUND",
        })

    move_pairs = _build_reset_move_pairs(assignment.operations)

    if not move_pairs:
        raise HTTPException(status_code=400, detail={
            "type": "ValidationError",
            "message": "No organized file operations were found for this assignment",
            "code": "NO_MOVED_FILES",
        })

    # The per-row claim, so the auto-processor and the other queue actions leave it alone meanwhile.
    with queue_service.lock:
        try:
            queue_service.claim_locked(queue_item)
        except QueueItemBusy as exc:
            raise _busy_conflict(exc)
    try:
        reset_result = _apply_reset_move_pairs(file_manager, move_pairs)
        reset_results = reset_result["reset_results"]
        failures = reset_result["failures"]
        await _relocate_reset_files(db, reset_results)

        # Update the assignment (and its primary file, if any) status after reset attempt.
        assignment.organization_status = "pending" if len(failures) == 0 else "failed"
        if assignment.primary_file_id:
            media_file = await db.get(MediaFile, assignment.primary_file_id)
            if media_file is not None:
                media_file.organization_status = "pending" if len(failures) == 0 else "failed"
                media_file.target_path = None
        await db.commit()

        with queue_service.lock:
            queue_item.status = "needs_review"
            queue_item.last_error = None if len(failures) == 0 else "; ".join(failures)
            queue_item.processed_at = None

        # The file is back in its source folder: the stored path is where it had been
        # organized to, so resolve a fresh proposal for it and its group.
        await queue_service.refresh_proposals([queue_item.id])
        await queue_service._persist_queue_item(queue_item)
    finally:
        queue_service.release_claim(queue_item)

    return {
        "success": len(failures) == 0,
        "data": {
            "item": queue_item.to_dict(),
            "assignmentId": queue_item.assignment_id,
            "filesAttempted": len(move_pairs),
            "filesReset": sum(1 for r in reset_results if r.get("success")),
            "errors": failures,
        },
        "timestamp": str(int(time.time())),
    }


_UNDO_STATUS = {
    "QUEUE_ITEM_NOT_FOUND": 404,
    "QUEUE_ITEM_BUSY": 409,
    "NOTHING_TO_UNDO": 400,
    "UNDO_CONFLICT": 409,
}


@router.post("/queue/undo")
async def undo_ingress_item(payload: QueueUndoRequest, req: Request):
    """Undo an executed queue item from its recorded ingest_operations.

    Moves each file back to where it was, in reverse order, but only while every
    recorded destination still exists with the recorded size; otherwise nothing
    is touched (409). The item returns to needs_review with a fresh proposal.
    """
    queue_service = req.app.state.ingress_queue_service
    db_session_factory = getattr(queue_service, "db_session_factory", None)
    if db_session_factory is None:
        raise HTTPException(status_code=503, detail={
            "type": "ServiceUnavailable",
            "message": "Undo needs the database that records ingest operations",
            "code": "OPERATION_LOG_UNAVAILABLE",
        })

    undo_service = IngestUndoService(
        operation_log=OperationLog(db_session_factory),
        file_manager=req.app.state.file_manager,
        queue_service=queue_service,
        db_session_factory=db_session_factory,
    )
    try:
        result = await undo_service.undo_queue_item(payload.itemId)
    except UndoError as exc:
        raise HTTPException(status_code=_UNDO_STATUS.get(exc.code, 400), detail={
            "type": "UndoError",
            "message": str(exc),
            "code": exc.code,
            "problems": exc.problems,
        })

    return {
        "success": result["success"],
        "data": result,
        "timestamp": str(int(time.time())),
    }


@router.post("/queue/reset-completed-to-encoded")
async def reset_completed_items_to_encoded(req: Request, db: AsyncSession = Depends(get_db)):
    """Reset all completed organized queue items back to encoded paths."""
    queue_service = req.app.state.ingress_queue_service
    file_manager = req.app.state.file_manager

    with queue_service.lock:
        candidate_items = [
            item
            for item in queue_service.items_by_id.values()
            if item.status == "completed" and item.assignment_id
        ]

    if not candidate_items:
        return {
            "success": True,
            "data": {
                "itemsAttempted": 0,
                "itemsReset": 0,
                "filesAttempted": 0,
                "filesReset": 0,
                "errors": [],
            },
            "timestamp": str(int(time.time())),
        }

    items_reset = 0
    files_attempted = 0
    reset_item_ids: List[str] = []
    files_reset = 0
    errors: List[str] = []

    for queue_item in candidate_items:
        assignment = await db.get(MediaAssignment, queue_item.assignment_id)
        if assignment is None:
            errors.append(f"Assignment not found: {queue_item.assignment_id}")
            continue

        move_pairs = _build_reset_move_pairs(assignment.operations)
        if not move_pairs:
            errors.append(f"No moved files found for assignment: {queue_item.assignment_id}")
            continue

        with queue_service.lock:
            try:
                queue_service.claim_locked(queue_item)
            except QueueItemBusy as exc:
                errors.append(str(exc))
                continue
        try:
            files_attempted += len(move_pairs)

            reset_result = _apply_reset_move_pairs(file_manager, move_pairs)
            reset_results = reset_result["reset_results"]
            failures = reset_result["failures"]
            files_reset += sum(1 for r in reset_results if r.get("success"))
            await _relocate_reset_files(db, reset_results)

            assignment.organization_status = "pending" if len(failures) == 0 else "failed"
            if assignment.primary_file_id:
                media_file = await db.get(MediaFile, assignment.primary_file_id)
                if media_file is not None:
                    media_file.organization_status = "pending" if len(failures) == 0 else "failed"
                    media_file.target_path = None
            await db.commit()

            with queue_service.lock:
                queue_item.status = "needs_review"
                queue_item.last_error = None if len(failures) == 0 else "; ".join(failures)
                queue_item.processed_at = None

            await queue_service._persist_queue_item(queue_item)
        finally:
            queue_service.release_claim(queue_item)
        reset_item_ids.append(queue_item.id)

        if len(failures) == 0:
            items_reset += 1
        else:
            errors.extend(failures)

    # One refresh for the whole batch: the files are back in their source folders.
    if reset_item_ids:
        await queue_service.refresh_proposals(reset_item_ids)

    return {
        "success": len(errors) == 0,
        "data": {
            "itemsAttempted": len(candidate_items),
            "itemsReset": items_reset,
            "filesAttempted": files_attempted,
            "filesReset": files_reset,
            "errors": errors,
        },
        "timestamp": str(int(time.time())),
    }


@router.get("/queue/status-map")
async def get_queue_status_map(
    req: Request,
    filePath: Optional[List[str]] = Query(default=None, description="only these file paths (repeatable)"),
):
    """Return a file_path -> {status, confidence, title, queue_item_id} map for the queue items.

    With ``filePath`` (repeatable) only those paths are answered, so a page that follows a few
    files (the rip results) does not download the whole queue on every refresh.
    """
    queue_service = req.app.state.ingress_queue_service
    all_items: List[Dict[str, Any]] = queue_service.get_queue_items()
    wanted = set(filePath) if filePath else None

    status_map: Dict[str, Any] = {}
    for item in all_items:
        if wanted is not None and item["file_path"] not in wanted:
            continue
        best_match = item.get("best_match") or {}
        status_map[item["file_path"]] = {
            "status": item["status"],
            "confidence": item.get("confidence_score"),
            "title": best_match.get("title"),
            "queue_item_id": item["id"],
        }

    return {
        "success": True,
        "data": status_map,
        "timestamp": str(int(time.time())),
    }


@router.get("/health")
async def get_ingress_health(req: Request):
    """Check accessibility of ingress, destination, and NAS typed-subfolder paths."""
    import socket

    runtime_config: Dict[str, Any] = req.app.state.ingress_runtime_config
    ingress_paths = runtime_config.get("defaultIngressPaths") or storage_paths.ingest_roots()

    path_checks = []
    for path in ingress_paths:
        exists = os.path.exists(path)
        path_checks.append({
            "path": path,
            "exists": exists,
            "readable": os.access(path, os.R_OK) if exists else False,
        })

    dest_base = storage_paths.library_root()
    dest_exists = os.path.exists(dest_base)

    # NAS connectivity check (TCP port 445 / CIFS)
    nas_host = settings.nas_host
    nas_reachable = False
    if nas_host:
        try:
            with socket.create_connection((nas_host, 445), timeout=2):
                nas_reachable = True
        except OSError:
            nas_reachable = False

    # Check each typed destination subfolder (the four category folders; the
    # library has no needs-review holding folder any more).
    typed_folders = storage_paths.category_folders()
    subfolder_checks = []
    for folder in typed_folders:
        folder_path = os.path.join(dest_base, folder)
        exists = os.path.exists(folder_path)
        subfolder_checks.append({
            "name": folder,
            "path": folder_path,
            "exists": exists,
            "writable": os.access(folder_path, os.W_OK) if exists else False,
        })

    overall_healthy = (
        all(c["exists"] and c["readable"] for c in path_checks)
        and dest_exists
    )

    return {
        "success": True,
        "data": {
            "ingress_paths": path_checks,
            "destination": {
                "path": dest_base,
                "exists": dest_exists,
                "writable": os.access(dest_base, os.W_OK) if dest_exists else False,
            },
            "nas": {
                "host": nas_host,
                "reachable": nas_reachable,
            },
            "typed_folders": subfolder_checks,
            "healthy": overall_healthy,
        },
        "timestamp": str(int(time.time())),
    }


@router.post("/queue/add-files")
async def add_files_to_queue(payload: AddFilesRequest, req: Request):
    """Manually add existing files to the ingress queue for processing."""
    queue_service = req.app.state.ingress_queue_service

    added = []
    skipped = []
    errors = []

    for file_path in payload.filePaths:
        if not os.path.isfile(file_path):
            errors.append({"path": file_path, "reason": "File not found"})
            continue
        try:
            item = queue_service.add_manual_file(file_path, priority=payload.priority)
            if item is None:
                skipped.append({"path": file_path, "reason": "Only video files are queued for matching"})
                continue
            added.append({"file_path": file_path, "item_id": item.id, "status": item.status})
        except Exception as exc:
            errors.append({"path": file_path, "reason": str(exc)})

    return {
        "success": True,
        "data": {"added": added, "skipped": skipped, "errors": errors},
        "timestamp": str(int(time.time())),
    }


@router.get("/history")
async def get_ingress_processing_history(
    req: Request,
    limit: int = Query(default=100, ge=1, le=500),
):
    queue_service = req.app.state.ingress_queue_service
    history = await queue_service.get_processing_history_persisted(limit=limit)

    return {
        "success": True,
        "data": {
            "items": history,
            "count": len(history),
        },
        "timestamp": str(int(time.time())),
    }


@router.get("/config")
async def get_ingress_config(req: Request):
    runtime_config: Dict[str, Any] = req.app.state.ingress_runtime_config
    return {
        "success": True,
        "data": runtime_config,
        "timestamp": str(int(time.time())),
    }


# Persisted next to the runtime config, but written only by POST /watcher/start and /watcher/stop:
# whether the watcher should run. Read at startup; unset means MEDIA_LIBRARY_INGRESS_AUTO_START_WATCHER.
WATCHER_ENABLED_KEY = "watcherEnabled"

PROCESSING_PAUSED_WATCHER_STOPPED = "watcher_stopped"
PROCESSING_PAUSED_WATCHER_DOWN = "watcher_not_running"
PROCESSING_OFF = "auto_process_disabled"


def processing_state(app_state: Any, processor_running: Optional[bool] = None) -> Dict[str, Any]:
    """Whether the auto-processor is matching and filing queued files now, and why not.

    Stopping the watcher pauses it (as it always has); this makes that visible to the
    status the Inbox and Settings read. Manual actions and "process pending" always work.
    ``processor_running`` is passed by the processor loop itself; routes look at its task.
    """
    if processor_running is None:
        task = getattr(app_state, "ingress_auto_processor_task", None)
        processor_running = task is not None and not task.done()
    if not processor_running or not auto_process_enabled(app_state):
        return {"active": False, "reason": PROCESSING_OFF}
    watcher = getattr(app_state, "file_watcher_service", None)
    if watcher is None or not watcher.is_running:
        should_run = bool(getattr(app_state, "_watcher_should_run", False))
        return {
            "active": False,
            "reason": PROCESSING_PAUSED_WATCHER_DOWN if should_run else PROCESSING_PAUSED_WATCHER_STOPPED,
        }
    return {"active": True, "reason": None}


def auto_process_enabled(app_state: Any) -> bool:
    """The "Match new files automatically" switch as it is now.

    Read from the live runtime config on every pass of the processor loop, so a change saved
    by PUT /config applies at once; the saved value is loaded into that config at startup, so
    it survives a restart. Never saved: MEDIA_LIBRARY_INGRESS_AUTO_PROCESS_ENABLED.
    """
    runtime_config = getattr(app_state, "ingress_runtime_config", None)
    if isinstance(runtime_config, dict):
        value = runtime_config.get("autoProcessEnabled")
        if isinstance(value, bool):
            return value
    return bool(settings.ingress_auto_process_enabled)


def auto_process_interval_seconds(app_state: Any) -> int:
    """Seconds between processor passes when there is nothing to do (saved value, else settings)."""
    runtime_config = getattr(app_state, "ingress_runtime_config", None)
    value = runtime_config.get("autoProcessIntervalSeconds") if isinstance(runtime_config, dict) else None
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        value = settings.ingress_auto_process_interval_seconds
    return max(1, int(value))


def watcher_wanted_at_startup(persisted_config: Dict[str, Any]) -> bool:
    """The watcher's state saved by the last start/stop, else MEDIA_LIBRARY_INGRESS_AUTO_START_WATCHER."""
    saved = (persisted_config or {}).get(WATCHER_ENABLED_KEY)
    if isinstance(saved, bool):
        return saved
    return bool(settings.ingress_auto_start_watcher)


async def _remember_watcher_enabled(req: Request, db: AsyncSession, enabled: bool) -> bool:
    """Persist the watcher's on/off so a restart restores it. False when it could not be saved."""
    try:
        persisted = normalize_config_overrides(await storage_paths.load_persisted_config(db))
        persisted[WATCHER_ENABLED_KEY] = enabled
        await storage_paths.save_persisted_config(db, persisted)
    except Exception as exc:  # pylint: disable=broad-except
        logger.warning("Could not save the watcher state; a restart will use the default", error=str(exc))
        return False
    runtime_config = getattr(req.app.state, "ingress_runtime_config", None)
    if isinstance(runtime_config, dict):
        runtime_config[WATCHER_ENABLED_KEY] = enabled
    return True


def normalize_config_overrides(overrides: Dict[str, Any]) -> Dict[str, Any]:
    """Keep the known, non-null runtime-config keys; clean the path values."""
    known = set(UpdateConfigRequest.model_fields) | {WATCHER_ENABLED_KEY}
    cleaned = {key: value for key, value in (overrides or {}).items() if key in known and value is not None}
    if storage_paths.LIBRARY_ROOT_KEY in cleaned:
        cleaned[storage_paths.LIBRARY_ROOT_KEY] = storage_paths.clean_root(cleaned[storage_paths.LIBRARY_ROOT_KEY])
        if not cleaned[storage_paths.LIBRARY_ROOT_KEY]:
            cleaned.pop(storage_paths.LIBRARY_ROOT_KEY)
    if storage_paths.INGEST_ROOTS_KEY in cleaned:
        roots = [storage_paths.clean_root(path) for path in cleaned[storage_paths.INGEST_ROOTS_KEY] or []]
        roots = [path for path in roots if path]
        if roots:
            cleaned[storage_paths.INGEST_ROOTS_KEY] = roots
        else:
            cleaned.pop(storage_paths.INGEST_ROOTS_KEY)
    return cleaned


def apply_runtime_config(app_state: Any, overrides: Dict[str, Any]) -> Dict[str, Any]:
    """Apply persisted runtime-config overrides to the running services.

    Paths go to the storage-path resolver, which every service asks at call
    time, so a new library or ingest root applies everywhere. Returns the
    runtime config dict served by ``GET /config``.
    """
    cleaned = normalize_config_overrides(overrides)
    storage_paths.set_overrides(cleaned)

    runtime_config: Dict[str, Any] = app_state.ingress_runtime_config
    runtime_config.update(cleaned)
    runtime_config[storage_paths.LIBRARY_ROOT_KEY] = storage_paths.library_root()
    runtime_config[storage_paths.INGEST_ROOTS_KEY] = storage_paths.ingest_roots()

    queue_service = getattr(app_state, "ingress_queue_service", None)
    if "autoAssignThreshold" in cleaned and queue_service is not None:
        queue_service.auto_assign_threshold = cleaned["autoAssignThreshold"]

    # "Auto-organize matched files" was saved but never reached the orchestrator.
    orchestrator = getattr(app_state, "assignment_orchestrator", None)
    if isinstance(cleaned.get("autoOrganizeEnabled"), bool) and orchestrator is not None:
        orchestrator.auto_organize_enabled = cleaned["autoOrganizeEnabled"]

    auto_matcher_service = getattr(app_state, "auto_matcher_service", None)
    if (
        "defaultMetadataSource" in cleaned
        and auto_matcher_service is not None
        and hasattr(auto_matcher_service, "set_metadata_source")
    ):
        auto_matcher_service.set_metadata_source(cleaned["defaultMetadataSource"])

    return runtime_config


@router.put("/config")
async def update_ingress_config(
    payload: UpdateConfigRequest,
    req: Request,
    db: AsyncSession = Depends(get_db),
):
    """Update the runtime ingress config and persist it to app_config.

    Only the fields sent are stored (merged over earlier saves); a field never
    saved keeps following settings/env. The library and ingest roots apply to
    every service through services.storage_paths.
    """
    updates = normalize_config_overrides(payload.model_dump(exclude_none=True))
    persisted = normalize_config_overrides(await storage_paths.load_persisted_config(db))
    persisted.update(updates)
    await storage_paths.save_persisted_config(db, persisted)
    runtime_config = apply_runtime_config(req.app.state, persisted)

    return {
        "success": True,
        "data": runtime_config,
        "timestamp": str(int(time.time())),
    }


@router.get("/retention/preview")
async def preview_ingress_retention(
    completedDays: Optional[int] = Query(default=None, ge=0),
    ignoredDays: Optional[int] = Query(default=None, ge=0),
    dismissedDays: Optional[int] = Query(default=None, ge=0),
    goneDays: Optional[int] = Query(default=None, ge=0),
    historyDays: Optional[int] = Query(default=None, ge=0),
):
    """How many rows a retention pass would delete, with the configured windows or the ones given.

    Nothing is deleted. The closed-row targets are counted as if
    MEDIA_LIBRARY_RETENTION_CLOSED_QUEUE_ENABLED were on, so the counts show what turning it
    on (or a shorter window) would remove. A closed-row window (ignored, dismissed, gone) of 0
    leaves that state alone.
    """
    from db.database import AsyncSessionLocal
    from services.retention_service import retention_preview

    data = await retention_preview(
        AsyncSessionLocal,
        completed_queue_days=completedDays,
        ignored_queue_days=ignoredDays,
        dismissed_queue_days=dismissedDays,
        gone_queue_days=goneDays,
        history_days=historyDays,
    )
    return {"success": True, "data": data, "timestamp": str(int(time.time()))}