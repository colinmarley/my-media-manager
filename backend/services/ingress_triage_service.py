"""DB-backed triage layer for the ingress queue: grouped listing and bulk actions.

Grouped listings and bulk actions read the persisted `ingress_queue` table so items
detected before a restart stay groupable, pageable and triageable without re-scanning.
"""

import os
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import Float, String, and_, case, cast, func, or_, select, tuple_
from sqlalchemy.engine import Row

from config.settings import settings
from db.database import AsyncSessionLocal
from db.models import IngressQueueItem as DBQueueItem
from services.ingress_queue_service import (
    QUEUE_ALL_STATUSES,
    QUEUE_COMPLETED,
    QUEUE_IGNORED,
    QUEUE_PROCESSING,
    VALID_CLASSIFICATION_OVERRIDES,
    QueueItemBusy,
    queue_item_from_row,
)
from utils.logging import logger

MEDIA_TYPE_MOVIE = "movie"
MEDIA_TYPE_SERIES = "series"
MEDIA_TYPE_EPISODE = "episode"
MEDIA_TYPE_UNCLASSIFIED = "unclassified"
QUEUE_GROUP_MEDIA_TYPES = (MEDIA_TYPE_MOVIE, MEDIA_TYPE_SERIES, MEDIA_TYPE_EPISODE, MEDIA_TYPE_UNCLASSIFIED)

BULK_ACCEPT = "accept"
BULK_IGNORE = "ignore"
BULK_RETRY = "retry"
BULK_CLASSIFY = "classify"
BULK_ACTIONS = (BULK_ACCEPT, BULK_IGNORE, BULK_RETRY, BULK_CLASSIFY)
# `processing` is never actionable in bulk: the auto-processor holds the item and would overwrite the outcome
# when it persists (an ignored file could still be organized). The queue service refuses it too.
BULK_ACTION_STATUSES: Dict[str, Tuple[str, ...]] = {
    BULK_ACCEPT: tuple(
        status for status in QUEUE_ALL_STATUSES if status not in (QUEUE_COMPLETED, QUEUE_IGNORED, QUEUE_PROCESSING)
    ),
    BULK_IGNORE: tuple(status for status in QUEUE_ALL_STATUSES if status not in (QUEUE_IGNORED, QUEUE_PROCESSING)),
    BULK_RETRY: ("pending", "needs_review", "failed", "dismissed"),
    BULK_CLASSIFY: ("pending", "auto_assigned", "needs_review", "failed", "dismissed"),
}

MAX_GROUP_PAGE_SIZE = 50
MAX_PREVIEW_ITEMS = 10
MAX_PREVIEW_ROWS = MAX_GROUP_PAGE_SIZE * MAX_PREVIEW_ITEMS  # a full page of full previews; a hard cap all the same
MAX_GROUP_ITEMS = 1000

# Issue #34 grouping knobs: one group per parsed title inside a folder, or one per source folder.
QUEUE_GROUP_BY_TITLE = "parsed_title"
QUEUE_GROUP_BY_FOLDER = "source_folder"
QUEUE_GROUP_BY: Tuple[str, ...] = (QUEUE_GROUP_BY_TITLE, QUEUE_GROUP_BY_FOLDER)

# Rows whose parsed_info/best_match carry no title land in this bucket instead of the file name.
UNPARSED_TITLE_BUCKET = "(unparsed)"

# --- Jev ingest classifier (issue #36) -------------------------------------------------------
# The classifier (services/ingest_ai_classifier.py, feat/jev-ingest-decisions) owns the answer it
# stores at parsed_info["ai_classification"]: {label, confidence, probabilities, model, group_size,
# latency_ms, classified_at, demoted_from_main}. Triage only reads that shape: it never classifies,
# and a manual classification_override always outranks an AI answer.
AI_LABEL_MAIN = "main_feature"
AI_LABEL_ALTERNATE = "alternate_version"
AI_LABEL_SPECIAL = "special_feature"
AI_LABELS = (AI_LABEL_MAIN, AI_LABEL_ALTERNATE, AI_LABEL_SPECIAL)
# `shadow` answers are advisory only (they never move queue status), `assist` lets a confident answer
# act like a classification override, `off` never classifies. The confidence env var is the floor the
# classifier applies and the floor a bulk accept can raise but never lower.
INGEST_AI_MODES = ("off", "shadow", "assist")
INGEST_AI_MODE_ENV = "MEDIA_LIBRARY_INGEST_AI_MODE"
INGEST_AI_MIN_CONFIDENCE_ENV = "MEDIA_LIBRARY_INGEST_AI_MIN_CONFIDENCE"
DEFAULT_AI_MIN_CONFIDENCE = 0.70


class TriageQueryError(RuntimeError):
    """A triage query failed in Postgres; callers surface it instead of an empty result."""


def _matched(field: str) -> Any:
    """Read a JSON text field from best_match, falling back to parsed_info."""
    return func.coalesce(
        func.nullif(DBQueueItem.best_match[field].as_string(), ""),
        func.nullif(DBQueueItem.parsed_info[field].as_string(), ""),
    )


_MEDIA_TYPE = func.lower(_matched("media_type"))

GROUP_MEDIA_TYPE = case(
    (_MEDIA_TYPE.in_((MEDIA_TYPE_MOVIE, "movie_fallback")), MEDIA_TYPE_MOVIE),
    (_MEDIA_TYPE == MEDIA_TYPE_SERIES, MEDIA_TYPE_SERIES),
    (_MEDIA_TYPE == MEDIA_TYPE_EPISODE, MEDIA_TYPE_EPISODE),
    else_=MEDIA_TYPE_UNCLASSIFIED,
)
GROUP_PATH = func.coalesce(DBQueueItem.ingress_path, "")
_PARSED_TITLE = func.trim(func.regexp_replace(func.coalesce(_matched("title"), ""), r"\s+", " ", "g"))
GROUP_TITLE = func.lower(func.coalesce(func.nullif(_PARSED_TITLE, ""), UNPARSED_TITLE_BUCKET))

# `source_folder` is the rip folder the file landed in: the first path segment of file_path below
# its ingress root (`ingress_path`), empty when the file sits directly in that root. Grouping by the
# raw ingress_path column would collapse every rip under one watched root into a single group.
_INGRESS_ROOT = func.rtrim(GROUP_PATH, "/")
_INGRESS_ROOT_PREFIX = func.concat(_INGRESS_ROOT, "/")
_RELATIVE_PATH = case(
    (
        and_(
            DBQueueItem.ingress_path.isnot(None),
            _INGRESS_ROOT != "",
            func.strpos(DBQueueItem.file_path, _INGRESS_ROOT_PREFIX) == 1,
        ),
        func.substr(DBQueueItem.file_path, func.length(_INGRESS_ROOT_PREFIX) + 1),
    ),
    else_="",
)
GROUP_SOURCE_FOLDER = case(
    (
        func.strpos(_RELATIVE_PATH, "/") > 0,
        func.substr(_RELATIVE_PATH, 1, func.strpos(_RELATIVE_PATH, "/") - 1),
    ),
    else_="",
)

# The Jev answer as SQL, for the per-group roll-up: label presence, its confidence, and the heuristic
# it is measured against. The heuristic is the filename parser's hint (main feature when it had none);
# a manual classification_override is deliberately not the heuristic, because a human correction is
# not a second machine opinion and would distort agree/conflict.
_AI_ANSWER = DBQueueItem.parsed_info["ai_classification"]
_AI_LABEL = func.nullif(_AI_ANSWER["label"].as_string(), "")
_AI_CONFIDENCE = func.cast(func.nullif(_AI_ANSWER["confidence"].as_string(), ""), Float)
_HEURISTIC_LABEL = func.coalesce(
    func.nullif(DBQueueItem.parsed_info["classification_hint"].as_string(), ""), AI_LABEL_MAIN,
)

GROUP_EXPRS = (GROUP_MEDIA_TYPE, GROUP_PATH, GROUP_TITLE)
FOLDER_EXPRS = (GROUP_MEDIA_TYPE, GROUP_PATH, GROUP_SOURCE_FOLDER)


def group_exprs_for(group_by: str) -> Tuple[Any, ...]:
    """SQL grouping expressions; media type and ingress path always scope the group."""
    return FOLDER_EXPRS if group_by == QUEUE_GROUP_BY_FOLDER else GROUP_EXPRS


def source_folder_for(ingress_path: Any, file_path: Any) -> str:
    """Python mirror of GROUP_SOURCE_FOLDER, so previews land in the group the query built."""
    root = str(ingress_path or "").rstrip("/")
    path = str(file_path or "")
    if not root or not path.startswith(f"{root}/"):
        return ""
    relative = path[len(root) + 1:]
    folder, separator, _ = relative.partition("/")
    return folder if separator else ""


def ai_settings() -> Dict[str, Any]:
    """Classifier mode + confidence floor, as triage needs to label an answer and gate a bulk accept.

    The environment variable wins when it is set (it is what the classifier was configured from, and
    tests change it at runtime), then the settings field; MEDIA_LIBRARY_INGEST_AI_MIN_CONFIDENCE stays a
    hard lower bound on any threshold a client asks for.
    """
    mode = str(os.getenv(INGEST_AI_MODE_ENV) or getattr(settings, "ingest_ai_mode", None) or "").strip().lower()
    raw: Any = os.getenv(INGEST_AI_MIN_CONFIDENCE_ENV)
    if raw in (None, ""):
        raw = getattr(settings, "ingest_ai_min_confidence", None)
    try:
        floor = float(raw)
    except (TypeError, ValueError):
        floor = DEFAULT_AI_MIN_CONFIDENCE
    return {
        "mode": mode if mode in INGEST_AI_MODES else "off",
        "min_confidence": max(0.0, min(floor, 1.0)),
    }


def ai_answer(parsed_info: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The stored Jev answer, or None when this file has no AI answer at all."""
    answer = (parsed_info or {}).get("ai_classification")
    if not isinstance(answer, dict) or str(answer.get("label") or "") not in AI_LABELS:
        return None
    return answer


def ai_confidence(answer: Optional[Dict[str, Any]]) -> Optional[float]:
    """An answer's 0-1 confidence, or None when it carries no usable number."""
    try:
        confidence = float((answer or {}).get("confidence"))
    except (TypeError, ValueError):
        return None
    return confidence if 0.0 <= confidence <= 1.0 else None


def _iso(value: Any) -> Optional[str]:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value) if value is not None else None


def _earlier(current: Optional[str], candidate: Optional[str]) -> Optional[str]:
    return candidate if current is None or (candidate is not None and candidate < current) else current


def _later(current: Optional[str], candidate: Optional[str]) -> Optional[str]:
    return candidate if current is None or (candidate is not None and candidate > current) else current


def _page_key(group: Dict[str, Any], by_folder: bool) -> Tuple[str, str, str]:
    """A listed group's key in GROUP_EXPRS / FOLDER_EXPRS order (what _load_previews selects by)."""
    third = group["source_folder"] if by_folder else group["title"]
    return (group["media_type"], group["ingress_path"], str(third or ""))


def item_group_key(item: Dict[str, Any]) -> Tuple[str, str, str, str]:
    """Mirror GROUP_EXPRS/FOLDER_EXPRS in python (media type, path, title, source folder)."""
    best_match = item.get("best_match") or {}
    parsed_info = item.get("parsed_info") or {}
    media_type = str(best_match.get("media_type") or parsed_info.get("media_type") or "").lower()
    if media_type in (MEDIA_TYPE_MOVIE, "movie_fallback"):
        bucket = MEDIA_TYPE_MOVIE
    elif media_type == MEDIA_TYPE_SERIES:
        bucket = MEDIA_TYPE_SERIES
    elif media_type == MEDIA_TYPE_EPISODE:
        bucket = MEDIA_TYPE_EPISODE
    else:
        bucket = MEDIA_TYPE_UNCLASSIFIED
    title = " ".join(str(best_match.get("title") or parsed_info.get("title") or "").split()).lower()
    return (
        bucket,
        str(item.get("ingress_path") or ""),
        title or UNPARSED_TITLE_BUCKET,
        source_folder_for(item.get("ingress_path"), item.get("file_path")),
    )


class IngressTriageService:
    """Grouped ingress queue listing plus partial-success bulk actions."""

    def __init__(self, queue_service: Any, db_session_factory: Optional[Any] = None) -> None:
        self.queue_service = queue_service
        self.db_session_factory = (
            db_session_factory
            or getattr(queue_service, "db_session_factory", None)
            or AsyncSessionLocal
        )

    async def get_queue_groups(
        self,
        *,
        statuses: Optional[Sequence[str]] = None,
        media_types: Optional[Sequence[str]] = None,
        ingress_paths: Optional[Sequence[str]] = None,
        search: Optional[str] = None,
        limit: int = 25,
        offset: int = 0,
        preview_size: int = MAX_PREVIEW_ITEMS,
        group_by: str = QUEUE_GROUP_BY_TITLE,
    ) -> Dict[str, Any]:
        """Return Postgres-grouped queue rows: title/source folder/media type with counts and previews."""
        group_by = str(group_by or QUEUE_GROUP_BY_TITLE).strip().lower()
        if group_by not in QUEUE_GROUP_BY:
            raise ValueError(f"Unsupported group_by '{group_by}', expected one of {', '.join(QUEUE_GROUP_BY)}")
        by_folder = group_by == QUEUE_GROUP_BY_FOLDER

        requested_statuses = [str(status) for status in (statuses or []) if status]
        page_size = max(1, min(int(limit or 25), MAX_GROUP_PAGE_SIZE))
        page_offset = max(0, int(offset or 0))
        preview_size = max(0, min(int(preview_size or MAX_PREVIEW_ITEMS), MAX_PREVIEW_ITEMS))

        filters = self._filters(media_types, ingress_paths, search)
        groups, status_counts = self._collect_groups(
            await self._fetch(self._group_statement(filters, group_by)), requested_statuses, group_by
        )

        page = groups[page_offset:page_offset + page_size]
        keys = [_page_key(group, by_folder) for group in page]
        bucketed = (
            await self._load_previews(filters, requested_statuses, keys, group_by, preview_size)
            if keys and preview_size else {}
        )
        for group, key in zip(page, keys):
            group["preview_items"] = bucketed.get(key, [])[:preview_size]

        return {
            "groups": page,
            "total_groups": len(groups),
            "total_items": sum(group["matching_count"] for group in groups),
            "status_counts": status_counts,
            # How the answers counted in `ai_summary` / preview_items were produced, and the floor a
            # bulk accept cannot go under. mode == "off" is why rows legitimately show no AI answer.
            "ai": ai_settings(),
            "group_by": group_by,
            "limit": page_size,
            "offset": page_offset,
            "preview_size": preview_size,
        }

    async def bulk_action(
        self,
        *,
        action: str,
        item_ids: Optional[Sequence[str]] = None,
        group: Optional[Dict[str, Any]] = None,
        statuses: Optional[Sequence[str]] = None,
        classification: Optional[str] = None,
        exclude_item_ids: Optional[Sequence[str]] = None,
        min_confidence: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Apply accept/ignore/retry/classify to selected items or a whole group, item by item.

        `min_confidence` gates an action on the Jev answer's confidence: items with no answer, or with
        one under the floor, are reported as skipped per item rather than accepted anyway. The
        configured MEDIA_LIBRARY_INGEST_AI_MIN_CONFIDENCE is a hard lower bound, so a hand-crafted
        request cannot lower it.
        """
        normalized_action = str(action or "").strip().lower()
        if normalized_action not in BULK_ACTIONS:
            return {"error": f"Unsupported bulk action: {action}"}

        override = None
        if normalized_action == BULK_CLASSIFY:
            override = str(classification or "").strip().lower() or None
            if override is not None and override not in VALID_CLASSIFICATION_OVERRIDES:
                return {"error": f"Unsupported classification override: {classification}"}

        targets = [str(item_id) for item_id in (item_ids or [])]
        group_truncated = False
        if group:
            group_ids, group_truncated = await self.resolve_group(group, statuses=statuses)
            targets.extend(group_ids)
        if not targets:
            return {"error": "Bulk actions require item_ids or a group selector"}

        excluded = {str(item_id) for item_id in (exclude_item_ids or [])}
        confidence_floor = None
        if min_confidence is not None:
            try:
                requested_floor = float(min_confidence)
            except (TypeError, ValueError):
                return {"error": f"Unsupported minimum confidence: {min_confidence}"}
            confidence_floor = max(requested_floor, ai_settings()["min_confidence"])
        batch_id = str(uuid.uuid4())
        history_extra = {"batch_id": batch_id, "action": normalized_action, "source": "bulk"}
        results: List[Dict[str, Any]] = []
        seen: set[str] = set()
        for item_id in targets:
            if not item_id or item_id in seen or item_id in excluded:
                continue
            seen.add(item_id)
            results.append(
                await self._apply_bulk_item(
                    batch_id, history_extra, normalized_action, item_id, override, min_confidence=confidence_floor,
                )
            )

        summary = {
            "batch_id": batch_id,
            "action": normalized_action,
            "requested": len(results),
            "succeeded": sum(1 for result in results if result["status"] == "succeeded"),
            "failed": sum(1 for result in results if result["status"] == "failed"),
            "skipped": sum(1 for result in results if result["status"] == "skipped"),
            # A group selector acts on at most MAX_GROUP_ITEMS items, oldest first; when it matched
            # more, the caller repeats the request (or narrows it) to work through the rest.
            "group_truncated": group_truncated,
            "group_limit": MAX_GROUP_ITEMS,
            # What the items were really gated on: the caller's threshold raised to the configured
            # floor, so the response can tell the two apart.
            "confidence_floor": confidence_floor,
            "results": results,
        }
        logger.info(
            "Ingress bulk action finished",
            batch_id=batch_id,
            action=normalized_action,
            requested=summary["requested"],
            succeeded=summary["succeeded"],
            failed=summary["failed"],
            skipped=summary["skipped"],
        )
        return summary

    async def resolve_group_item_ids(
        self,
        group: Optional[Dict[str, Any]],
        statuses: Optional[Sequence[str]] = None,
    ) -> List[str]:
        """Resolve a group selector (media_type/ingress_path/title, any subset) to queue item ids."""
        ids, _ = await self.resolve_group(group, statuses=statuses)
        return ids

    async def resolve_group(
        self,
        group: Optional[Dict[str, Any]],
        statuses: Optional[Sequence[str]] = None,
    ) -> Tuple[List[str], bool]:
        """Group selector -> (the first MAX_GROUP_ITEMS item ids, oldest first; whether more matched)."""
        filters = []
        selector = group or {}
        expressions = (
            (GROUP_MEDIA_TYPE, "media_type"),
            (GROUP_PATH, "ingress_path"),
            (GROUP_SOURCE_FOLDER, "source_folder"),
            (GROUP_TITLE, "title"),
        )
        for expression, field in expressions:
            value = selector.get(field)
            if value is not None:
                filters.append(expression == str(value))
        if not filters:
            return [], False
        filters.append(DBQueueItem.file_missing_since.is_(None))
        if statuses:
            filters.append(DBQueueItem.status.in_([str(status) for status in statuses]))

        statement = (
            select(DBQueueItem)
            .where(*filters)
            .order_by(DBQueueItem.queued_at, DBQueueItem.id)
            .limit(MAX_GROUP_ITEMS + 1)
        )
        rows = await self._fetch(statement)
        truncated = len(rows) > MAX_GROUP_ITEMS
        rows = rows[:MAX_GROUP_ITEMS]
        if truncated:
            logger.warning("Ingress bulk group selector over the item cap", limit=MAX_GROUP_ITEMS, group=group)
        self.queue_service.hydrate_items(rows)
        return [str(row.id) for row in rows if getattr(row, "id", None)], truncated

    async def _apply_bulk_item(
        self,
        batch_id: str,
        history_extra: Dict[str, Any],
        action: str,
        item_id: str,
        override: Optional[str],
        min_confidence: Optional[float] = None,
    ) -> Dict[str, Any]:
        item = self.queue_service.get_item(item_id) or await self._hydrate_item(item_id)
        if item is None:
            return self._result(item_id, action, "failed", error="Queue item not found")

        current_status = str(item.get("status") or "")
        if current_status not in BULK_ACTION_STATUSES[action]:
            return self._result(
                item_id,
                action,
                "skipped",
                error=f"Cannot {action} an item in status '{current_status}'",
                item_status=current_status,
            )

        if min_confidence is not None:
            # An item with no Jev answer has nothing to measure against the floor, so it stays put:
            # accepting blind is exactly how a hand-crafted item id would sneak under the threshold.
            confidence = ai_confidence(ai_answer(item.get("parsed_info")))
            if confidence is None:
                return self._result(
                    item_id,
                    action,
                    "skipped",
                    error=f"No Jev answer to check against the {min_confidence} confidence floor",
                    item_status=current_status,
                )
            if confidence < min_confidence:
                return self._result(
                    item_id,
                    action,
                    "skipped",
                    error=f"Jev confidence {confidence} is under the {min_confidence} floor",
                    item_status=current_status,
                )

        try:
            if action == BULK_ACCEPT:
                # Bulk accept is only reachable from POST /queue/bulk, i.e. a person's action.
                updated = await self.queue_service.mark_complete(
                    item_id, history_extra=history_extra, manual_action=True
                )
            elif action == BULK_IGNORE:
                updated = await self.queue_service.mark_ignored(item_id, history_extra=history_extra)
            elif action == BULK_RETRY:
                updated = await self.queue_service.retry_item(item_id, history_extra=history_extra)
            else:
                updated = await self.queue_service.update_classification(
                    item_id,
                    override,
                    history_extra=history_extra,
                )
        except QueueItemBusy as exc:  # it went `processing` after the status check above
            return self._result(item_id, action, "skipped", error=str(exc), item_status=QUEUE_PROCESSING)
        except ValueError as exc:
            return self._result(item_id, action, "failed", error=str(exc))

        if updated is None:
            return self._result(item_id, action, "failed", error=f"Queue item '{item_id}' is no longer actionable")

        final_status = str(updated.status)
        # Only accept can end in `failed` (organizing raised); classify leaves a failed item failed by design.
        if action == BULK_ACCEPT and final_status == "failed":
            return self._result(item_id, action, "failed", error=updated.last_error, item_status=final_status)
        return self._result(item_id, action, "succeeded", item_status=final_status)

    @staticmethod
    def _result(
        item_id: str,
        action: str,
        status: str,
        error: Optional[str] = None,
        item_status: Optional[str] = None,
    ) -> Dict[str, Any]:
        return {
            "item_id": item_id,
            "action": action,
            "status": status,
            "item_status": item_status,
            "error": error,
        }

    def _filters(
        self,
        media_types: Optional[Sequence[str]],
        ingress_paths: Optional[Sequence[str]],
        search: Optional[str],
    ) -> List[Any]:
        # Rows whose file left the ingest folder are listed apart (GET /queue/missing).
        filters: List[Any] = [DBQueueItem.file_missing_since.is_(None)]
        if media_types:
            filters.append(GROUP_MEDIA_TYPE.in_([str(media_type) for media_type in media_types]))
        if ingress_paths:
            filters.append(GROUP_PATH.in_([str(path) for path in ingress_paths]))
        if search and str(search).strip():
            # Match what was typed literally: `%` and `_` in a file name are not wildcards.
            literal = str(search).strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{literal}%"
            filters.append(or_(
                DBQueueItem.file_name.ilike(pattern, escape="\\"),
                cast(DBQueueItem.file_path, String).ilike(pattern, escape="\\"),
                GROUP_TITLE.ilike(pattern, escape="\\"),
                cast(DBQueueItem.proposed_path, String).ilike(pattern, escape="\\"),
            ))
        return filters

    def _group_statement(self, filters: Sequence[Any], group_by: str = QUEUE_GROUP_BY_TITLE) -> Any:
        by_folder = group_by == QUEUE_GROUP_BY_FOLDER
        labels = [GROUP_MEDIA_TYPE.label("media_type"), GROUP_PATH.label("ingress_path")]
        labels.append(
            GROUP_SOURCE_FOLDER.label("source_folder") if by_folder else GROUP_TITLE.label("title")
        )
        statement = (
            select(
                *labels,
                DBQueueItem.status.label("status"),
                func.count().label("item_count"),
                func.min(DBQueueItem.confidence_score).label("min_confidence"),
                func.max(DBQueueItem.confidence_score).label("max_confidence"),
                func.min(DBQueueItem.queued_at).label("first_queued_at"),
                func.max(DBQueueItem.queued_at).label("last_queued_at"),
                func.count().filter(_AI_LABEL.isnot(None)).label("ai_answered"),
                func.count().filter(_AI_LABEL.isnot(None), _AI_LABEL == _HEURISTIC_LABEL).label("ai_agree"),
                func.count().filter(_AI_LABEL.isnot(None), _AI_LABEL != _HEURISTIC_LABEL).label("ai_conflict"),
                func.min(_AI_CONFIDENCE).label("ai_confidence_min"),
            )
            .group_by(*group_exprs_for(group_by), DBQueueItem.status)
            .order_by(*group_exprs_for(group_by))
        )
        return statement.where(*filters) if filters else statement

    def _collect_groups(
        self,
        rows: Sequence[Any],
        requested_statuses: Sequence[str],
        group_by: str = QUEUE_GROUP_BY_TITLE,
    ) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
        by_folder = group_by == QUEUE_GROUP_BY_FOLDER
        groups: Dict[Tuple[str, str, Optional[str]], Dict[str, Any]] = {}
        status_counts: Dict[str, int] = {status: 0 for status in QUEUE_ALL_STATUSES}

        for row in rows:
            media_type = str(row.media_type or MEDIA_TYPE_UNCLASSIFIED)
            ingress_path = str(row.ingress_path or "")
            source_folder = str(getattr(row, "source_folder", "") or "")
            title = None if by_folder else str(row.title or "")
            key = (media_type, ingress_path, source_folder) if by_folder else (media_type, ingress_path, title)
            group = groups.get(key)
            if group is None:
                group = {
                    "group_key": (
                        {"media_type": media_type, "ingress_path": ingress_path, "title": None,
                         "source_folder": source_folder}
                        if by_folder
                        else {"media_type": media_type, "ingress_path": ingress_path, "title": title}
                    ),
                    "media_type": media_type,
                    "ingress_path": ingress_path,
                    "title": title,
                    "source_folder": source_folder,
                    "item_count": 0,
                    "matching_count": 0,
                    "status_counts": {},
                    "confidence_min": None,
                    "confidence_max": None,
                    "ai_summary": {"answered": 0, "missing": 0, "agree": 0, "conflict": 0, "min_confidence": None},
                    "first_queued_at": None,
                    "last_queued_at": None,
                    "preview_items": [],
                }
                groups[key] = group

            count = int(row.item_count or 0)
            status = str(row.status or "")
            group["item_count"] += count
            group["status_counts"][status] = group["status_counts"].get(status, 0) + count
            status_counts[status] = status_counts.get(status, 0) + count
            if not requested_statuses or status in requested_statuses:
                group["matching_count"] += count
                # Aggregated per (group, status) row by _group_statement, so the roll-up only counts
                # the statuses the caller asked to triage.
                summary = group["ai_summary"]
                summary["answered"] += int(getattr(row, "ai_answered", 0) or 0)
                summary["agree"] += int(getattr(row, "ai_agree", 0) or 0)
                summary["conflict"] += int(getattr(row, "ai_conflict", 0) or 0)
                if getattr(row, "ai_confidence_min", None) is not None:
                    lowest = float(row.ai_confidence_min)
                    summary["min_confidence"] = (
                        lowest if summary["min_confidence"] is None else min(summary["min_confidence"], lowest)
                    )
            if row.min_confidence is not None and (
                group["confidence_min"] is None or int(row.min_confidence) < group["confidence_min"]
            ):
                group["confidence_min"] = int(row.min_confidence)
            if row.max_confidence is not None and (
                group["confidence_max"] is None or int(row.max_confidence) > group["confidence_max"]
            ):
                group["confidence_max"] = int(row.max_confidence)
            group["first_queued_at"] = _earlier(group["first_queued_at"], _iso(row.first_queued_at))
            group["last_queued_at"] = _later(group["last_queued_at"], _iso(row.last_queued_at))

        ranked = sorted(
            groups.values(),
            key=lambda group: (
                group["media_type"], group["ingress_path"], group["source_folder"], group["title"] or "",
            ),
        )
        triaged = [group for group in ranked if group["matching_count"] > 0]
        for group in triaged:  # `missing` needs the group's whole matching count, which rows add up
            summary = group["ai_summary"]
            summary["missing"] = max(group["matching_count"] - summary["answered"], 0)
            if summary["min_confidence"] is not None:
                summary["min_confidence"] = round(summary["min_confidence"], 2)
        return triaged, status_counts

    async def _load_previews(
        self,
        filters: Sequence[Any],
        requested_statuses: Sequence[str],
        keys: Sequence[Tuple[str, str, str]],
        group_by: str,
        preview_size: int,
    ) -> Dict[Tuple[str, str, str], List[Dict[str, Any]]]:
        """Up to `preview_size` newest items for exactly the page's groups, bucketed by group key.

        Selected by key (row-value IN) with row_number() per group, never by an offset into a sorted
        listing: the page is ordered in Python and Postgres collates differently, so an offset window
        landed on the wrong rows. Each row carries its SQL group key, so bucketing can't disagree either.
        """
        exprs = group_exprs_for(group_by)
        item_filters = list(filters)
        if requested_statuses:
            item_filters.append(DBQueueItem.status.in_(list(requested_statuses)))
        item_filters.append(tuple_(*exprs).in_([tuple(key) for key in keys]))
        rank = func.row_number().over(
            partition_by=list(exprs),
            order_by=(DBQueueItem.queued_at.desc(), DBQueueItem.file_name, DBQueueItem.id),
        )
        ranked = (
            select(DBQueueItem.id.label("id"), rank.label("rn"),
                   *(expr.label(f"k{index}") for index, expr in enumerate(exprs)))
            .where(*item_filters)
            .subquery()
        )
        statement = (
            select(DBQueueItem, ranked.c.k0, ranked.c.k1, ranked.c.k2)
            .join(ranked, DBQueueItem.id == ranked.c.id)
            .where(ranked.c.rn <= preview_size)
            .order_by(ranked.c.k0, ranked.c.k1, ranked.c.k2, ranked.c.rn)
            .limit(MAX_PREVIEW_ROWS)
        )
        rows = await self._fetch(statement)

        by_folder = group_by == QUEUE_GROUP_BY_FOLDER
        entities, row_keys = [], []
        for row in rows:
            if isinstance(row, Row) and len(row) == 4:  # (item, k0, k1, k2) from Postgres
                entities.append(row[0])
                row_keys.append(tuple(str(part or "") for part in row[1:]))
            else:  # unit-test fakes hand back bare items: fall back to the python mirror of the key
                entities.append(row)
                row_keys.append(None)

        self.queue_service.hydrate_items(entities)
        bucketed: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = {}
        for entity, key in zip(entities, row_keys):
            payload = queue_item_from_row(entity)
            if payload is None:
                continue
            item = self.queue_service.get_item(payload["id"]) or payload
            if key is None:
                media_type, ingress_path, title, source_folder = item_group_key(item)
                key = (media_type, ingress_path, source_folder if by_folder else title)
            bucketed.setdefault(key, []).append(item)
        return bucketed

    async def _hydrate_item(self, item_id: str) -> Optional[Dict[str, Any]]:
        """Pull a DB-only queue row into the queue service so backlog items stay actionable."""
        hydrate = getattr(self.queue_service, "hydrate_item", None)
        return await hydrate(item_id) if hydrate else None

    async def _fetch(self, statement: Any) -> List[Any]:
        if self.db_session_factory is None:
            return []
        try:
            async with self.db_session_factory() as session:
                rows = (await session.execute(statement)).all()
        except Exception as exc:
            logger.error("Ingress queue triage query failed", error=str(exc))
            raise TriageQueryError("Ingress queue triage query failed") from exc
        # select(DBQueueItem) yields one-element Rows; unwrap them so callers read row.id, not row[0].id.
        return [
            row[0] if isinstance(row, Row) and len(row) == 1 and isinstance(row[0], DBQueueItem) else row
            for row in rows
        ]
