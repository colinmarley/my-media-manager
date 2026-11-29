"""The Activity page: what the app did to files, newest first, and whether it can be undone.

Three sources, merged into one list of entries:

* **filed** — an Inbox item whose plan ran: the ``ingest_operations`` moves of
  one ``queue_item_id``. Undo is :class:`services.ingest_operations.IngestUndoService`.
* **renamed** / **fixed** — moves made outside the Inbox (rename to the
  standard name, a compliance fix), grouped by ``batch_id``; a row from before
  batches existed is an entry of its own. Undo is
  :class:`services.ingest_operations.MoveUndoService`.
* **ignored** / **dismissed** — Inbox rows a person closed, while the file is
  still in the ingest folder. Undo puts the row back in the Inbox.

An entry id is ``item:<queue id>``, ``batch:<batch id>``, ``op:<operation id>``
or ``queue:<queue id>``; :func:`parse_entry_id` splits it again.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import or_, select

from db.models import IngestOperation, IngressQueueItem
from services import media_file_index
from services.ingest_operations import OP_MOVE, ORIGIN_COMPLIANCE, STATUS_DONE, STATUS_FAILED

KIND_FILED = "filed"
KIND_RENAMED = "renamed"
KIND_FIXED = "fixed"
KIND_IGNORED = "ignored"
KIND_DISMISSED = "dismissed"

# The page's filters, and the entry kinds each one shows.
FILTERS: Dict[str, Tuple[str, ...]] = {
    "all": (KIND_FILED, KIND_RENAMED, KIND_FIXED, KIND_IGNORED, KIND_DISMISSED),
    "filed": (KIND_FILED,),
    "renamed": (KIND_RENAMED, KIND_FIXED),
    "ignored": (KIND_IGNORED, KIND_DISMISSED),
}

STATE_DONE = "done"
STATE_UNDONE = "undone"
STATE_FAILED = "failed"

MOVED_AGAIN = "This file was moved again afterwards. Undo that change first."
CLOSED_ROW_LIMIT = 1000
FILES_SHOWN = 25
# Same text as IngressQueueService.MISSING_CLEARED_NOTE: rows closed because the file left.
GONE_NOTE = "File is no longer in the ingest folder"

ENTRY_PREFIXES = ("item", "batch", "op", "queue")


def parse_entry_id(entry_id: str) -> Tuple[str, str]:
    """``("item" | "batch" | "op" | "queue", id)``; raises ``ValueError`` for anything else."""
    prefix, _, value = str(entry_id or "").partition(":")
    if prefix not in ENTRY_PREFIXES or not value:
        raise ValueError(f"Not an activity entry id: {entry_id!r}")
    return prefix, value


def _aware(value: Any) -> Optional[datetime]:
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _iso(value: Any) -> Optional[str]:
    moment = _aware(value)
    return moment.isoformat() if moment else None


def _active(op: Any) -> bool:
    return op.status == STATUS_DONE and op.undone_at is None


def _group_key(op: Any) -> str:
    if op.queue_item_id:
        return f"item:{op.queue_item_id}"
    if op.batch_id:
        return f"batch:{op.batch_id}"
    return f"op:{op.id}"


def _move_entries(operations: List[Any]) -> List[Dict[str, Any]]:
    """One entry per Inbox item or batch from the recorded moves (``operations`` oldest first)."""
    groups: Dict[str, List[Any]] = {}
    for op in operations:
        groups.setdefault(_group_key(op), []).append(op)

    # Where a file went next: a move whose destination was moved again cannot be undone first.
    later_sources: Dict[str, List[Tuple[datetime, str]]] = {}
    for op in operations:
        if _active(op) and op.src:
            later_sources.setdefault(media_file_index.normalize_path(op.src), []).append(
                (_aware(op.created_at) or datetime.min.replace(tzinfo=timezone.utc), _group_key(op))
            )

    entries: List[Dict[str, Any]] = []
    for key, ops in groups.items():
        active = [op for op in ops if _active(op)]
        undone = [op for op in ops if op.status == STATUS_DONE and op.undone_at is not None]
        failed = [op for op in ops if op.status == STATUS_FAILED]
        shown = active or undone or failed or ops
        first = shown[0]
        if active:
            state = STATE_DONE
        elif undone:
            state = STATE_UNDONE
        else:
            state = STATE_FAILED

        blocked: Optional[str] = None
        for op in active:
            moved_at = _aware(op.created_at) or datetime.min.replace(tzinfo=timezone.utc)
            for when, group in later_sources.get(media_file_index.normalize_path(op.dst), []):
                if group != key and when > moved_at:
                    blocked = MOVED_AGAIN
        if first.queue_item_id:
            kind = KIND_FILED
        elif first.origin == ORIGIN_COMPLIANCE:
            kind = KIND_FIXED
        else:
            kind = KIND_RENAMED
        when = max(
            (_aware(op.executed_at) or _aware(op.created_at) for op in shown),
            key=lambda value: value or datetime.min.replace(tzinfo=timezone.utc),
        )
        entries.append({
            "id": key,
            "kind": kind,
            "at": _iso(when),
            "name": os.path.basename(str(first.dst or first.planned_dst or first.src or "")),
            "from": first.src,
            "to": first.dst or first.planned_dst,
            "fileCount": len(shown),
            "files": [{"from": op.src, "to": op.dst or op.planned_dst} for op in shown[:FILES_SHOWN]],
            "state": state,
            "undoneAt": _iso(max((op.undone_at for op in undone), default=None)) if state == STATE_UNDONE else None,
            "error": failed[0].error if failed and state == STATE_FAILED else None,
            "canUndo": state == STATE_DONE and blocked is None,
            "blockedReason": blocked if state == STATE_DONE else None,
        })
    return entries


def _closed_entry(row: Any) -> Dict[str, Any]:
    return {
        "id": f"queue:{row.id}",
        "kind": KIND_DISMISSED if row.status == KIND_DISMISSED else KIND_IGNORED,
        "at": _iso(row.processed_at) or _iso(row.updated_at) or _iso(row.queued_at),
        "name": row.file_name or os.path.basename(str(row.file_path or "")),
        "from": row.file_path,
        "to": None,
        "fileCount": 1,
        "files": [{"from": row.file_path, "to": None}],
        "state": STATE_DONE,
        "undoneAt": None,
        "error": None,
        "canUndo": True,
        "blockedReason": None,
    }


async def list_entries(session: Any, kind: str = "all", limit: int = 50, offset: int = 0) -> Dict[str, Any]:
    """``{items, total, counts}``: the page of entries for ``kind``, and how many each filter holds."""
    if kind not in FILTERS:
        raise ValueError(f"Unknown activity filter: {kind!r}")

    operations = list((await session.execute(
        select(IngestOperation).where(IngestOperation.op == OP_MOVE).order_by(IngestOperation.created_at)
    )).scalars().all())
    closed = list((await session.execute(
        select(IngressQueueItem)
        .where(
            IngressQueueItem.status.in_((KIND_IGNORED, KIND_DISMISSED)),
            IngressQueueItem.file_missing_since.is_(None),
            or_(IngressQueueItem.last_error.is_(None), IngressQueueItem.last_error != GONE_NOTE),
        )
        .order_by(IngressQueueItem.processed_at.desc().nulls_last())
        .limit(CLOSED_ROW_LIMIT)
    )).scalars().all())

    entries = _move_entries(operations) + [_closed_entry(row) for row in closed]
    entries.sort(key=lambda entry: entry["at"] or "", reverse=True)

    counts = {name: sum(1 for entry in entries if entry["kind"] in kinds) for name, kinds in FILTERS.items()}
    chosen = [entry for entry in entries if entry["kind"] in FILTERS[kind]]
    start = max(0, offset)
    return {"items": chosen[start:start + max(0, limit)], "total": len(chosen), "counts": counts}
