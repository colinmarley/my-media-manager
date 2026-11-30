"""
The Activity page: what the app did to files, and undo.

- ``GET /api/activity?kind=&limit=&offset=`` — ``{items, total, counts}``,
  newest first. ``kind`` is ``all`` (default), ``filed``, ``renamed`` or
  ``ignored``; ``counts`` has the size of each.
- ``POST /api/activity/undo`` ``{id}`` — undo one entry by its id:
  a filed Inbox item goes back to the ingest folder and to review, a rename or
  compliance fix is moved back, an ignored or dismissed file returns to the
  Inbox. Nothing is touched when the files no longer match what was recorded
  (409, with the reasons in ``problems``).
- ``GET /api/activity/deleted?limit=&offset=`` — catalog records that were
  deleted (``{items, total}``), and ``POST /api/activity/deleted/{id}/restore``
  to put one back (services/deleted_records.py).

See services/activity_service.py for the entry shape.
"""

from __future__ import annotations

import time
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from api.mobile_auth import require_any_auth
from db.database import get_db
from services import activity_service, deleted_records
from services.ingest_operations import IngestUndoService, MoveUndoService, OperationLog, UndoError
from services.ingress_queue_service import QueueItemBusy

router = APIRouter(
    prefix="/api/activity",
    tags=["Activity"],
    dependencies=[Depends(require_any_auth)],
)

MAX_LIMIT = 200

_UNDO_STATUS = {
    "QUEUE_ITEM_NOT_FOUND": 404,
    "OPERATION_NOT_FOUND": 404,
    "QUEUE_ITEM_BUSY": 409,
    "UNDO_CONFLICT": 409,
    "FILE_GONE": 409,
    "NOTHING_TO_UNDO": 400,
    "BAD_ENTRY": 400,
    "OPERATION_LOG_UNAVAILABLE": 503,
}


class ActivityUndoRequest(BaseModel):
    id: str


def _refuse(code: str, message: str, problems: Any = None) -> HTTPException:
    return HTTPException(status_code=_UNDO_STATUS.get(code, 400), detail={
        "type": "UndoError",
        "code": code,
        "message": message,
        "problems": list(problems or []),
    })


@router.get("")
async def list_activity(
    kind: str = Query("all"),
    limit: int = Query(50, ge=1, le=MAX_LIMIT),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    if kind not in activity_service.FILTERS:
        raise HTTPException(status_code=400, detail={
            "type": "ActivityError",
            "code": "BAD_FILTER",
            "message": f"kind must be one of: {', '.join(activity_service.FILTERS)}",
        })
    return await activity_service.list_entries(db, kind=kind, limit=limit, offset=offset)


@router.post("/undo")
async def undo_activity(payload: ActivityUndoRequest, req: Request):
    try:
        prefix, value = activity_service.parse_entry_id(payload.id)
    except ValueError as exc:
        raise _refuse("BAD_ENTRY", str(exc))

    queue_service = req.app.state.ingress_queue_service
    data: Dict[str, Any]

    if prefix == "queue":
        try:
            item = await queue_service.restore_item(value)
        except FileNotFoundError as exc:
            raise _refuse("FILE_GONE", str(exc))
        except QueueItemBusy as exc:
            raise _refuse("QUEUE_ITEM_BUSY", str(exc))
        except ValueError as exc:
            raise _refuse("NOTHING_TO_UNDO", str(exc))
        if item is None:
            raise _refuse("QUEUE_ITEM_NOT_FOUND", f"Queue item not found: {value}")
        data = {"success": True, "item": item.to_dict(), "message": "Put back in the Inbox."}
    else:
        db_session_factory = getattr(queue_service, "db_session_factory", None)
        if db_session_factory is None:
            raise _refuse("OPERATION_LOG_UNAVAILABLE", "Undo needs the database that records file moves")
        try:
            if prefix == "item":
                data = await IngestUndoService(
                    operation_log=OperationLog(db_session_factory),
                    file_manager=req.app.state.file_manager,
                    queue_service=queue_service,
                    db_session_factory=db_session_factory,
                ).undo_queue_item(value)
            else:
                service = MoveUndoService(db_session_factory, req.app.state.file_manager)
                data = await service.undo(
                    batch_id=value if prefix == "batch" else None,
                    operation_id=value if prefix == "op" else None,
                )
        except UndoError as exc:
            raise _refuse(exc.code, str(exc), exc.problems)
        restored = int(data.get("filesRestored") or 0)
        data["message"] = (
            f"Moved {restored} file{'' if restored == 1 else 's'} back."
            if data.get("success")
            else "Undo stopped part way: " + "; ".join(data.get("errors") or [])
        )

    return {"success": bool(data.get("success")), "data": data, "timestamp": str(int(time.time()))}


# ---------------------------------------------------------------------------
# Deleted catalog records (services/deleted_records.py)
# ---------------------------------------------------------------------------

_RESTORE_STATUS = {
    "NOT_FOUND": 404,
    "ALREADY_RESTORED": 409,
    "ID_TAKEN": 409,
    "DUPLICATE": 409,
    "UNKNOWN_KIND": 400,
}


@router.get("/deleted")
async def list_deleted(
    limit: int = Query(50, ge=1, le=MAX_LIMIT),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    """``{items, total}``: titles, discs, tapes, releases, wishlist entries and
    locations that were deleted, newest first, while retention keeps them."""
    return await deleted_records.list_entries(db, limit=limit, offset=offset)


@router.post("/deleted/{entry_id}/restore")
async def restore_deleted(entry_id: str, db: AsyncSession = Depends(get_db)):
    """Recreate a deleted record with its original id and data.

    ``{success, data: {entry, problems, message}}``; ``problems`` lists what
    could not be brought back (a file linked elsewhere since, say). Refused,
    with nothing changed, when something has that id again (409).
    """
    try:
        result = await deleted_records.restore(db, entry_id)
    except deleted_records.RestoreError as exc:
        await db.rollback()
        raise HTTPException(status_code=_RESTORE_STATUS.get(exc.code, 400), detail={
            "type": "RestoreError", "code": exc.code, "message": exc.message, "problems": [],
        }) from None
    await db.commit()
    try:
        from services import attention_service
        attention_service.invalidate_summary()
    except Exception:  # pylint: disable=broad-except
        pass
    entry = result["entry"]
    message = f"Restored {entry['name']}."
    if result["problems"]:
        message += " " + " ".join(result["problems"])
    return {
        "success": True,
        "data": {**result, "message": message},
        "timestamp": str(int(time.time())),
    }
