"""
Advisory checks on queue items: AI classification and content verification.

Neither changes an item's status, match or path by itself; the answers are stored in
parsed_info for the proposals and the review UI to use.
"""

import asyncio
import os
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy import select

from db.models import IngressQueueItem as DBIngressQueueItem
from services.content_verifier import claim_of, is_current
from services.ingress_queue import models
from services.ingress_queue.models import (
    QUEUE_COMPLETED,
    QUEUE_DISMISSED,
    QUEUE_FAILED,
    QUEUE_IGNORED,
    QUEUE_NEEDS_REVIEW,
    IngressQueueItem,
)
from services.ingress_queue.base import QueueBase
from utils.logging import logger


class ClassificationMixin(QueueBase):
    """AI classification of a folder group and content verification (advisory)."""

    @staticmethod
    def _ai_title_key(best_match: Dict[str, Any]) -> Tuple[str, Any]:
        return (str(best_match.get("title") or "").strip().lower(), best_match.get("year"))

    def _ai_group_members(self, item: IngressQueueItem) -> List[IngressQueueItem]:
        """Items from the same source folder that belong to the item's title.

        Unmatched siblings, and siblings matched only to generic companion
        labels ("Extras", "Special Features"), are included so the model sees
        the whole disc. Caller must hold self.lock.
        """
        source_root = self._resolve_source_root(item)
        title_key = self._ai_title_key(item.best_match or {})
        members = [item]
        for other_id in self.item_order:
            other = self.items_by_id[other_id]
            if other.id == item.id or other.status in (QUEUE_COMPLETED, QUEUE_FAILED, QUEUE_IGNORED, QUEUE_DISMISSED):
                continue
            if not self._is_video_file_path(other.file_path):
                continue
            if self._resolve_source_root(other) != source_root:
                continue
            other_match = other.best_match or {}
            if (
                other_match
                and self._ai_title_key(other_match) != title_key
                and not self.parser.is_generic_companion_label(other_match.get("title") or "")
            ):
                continue
            members.append(other)
        return members

    @staticmethod
    def ai_classifies(best_match: Optional[Dict[str, Any]]) -> bool:
        """The classifier labels movie folders (feature / other cut / bonus). Episodes are numbered from
        their file names and disc track maps instead, so a series folder is never sent to it."""
        media_type = str((best_match or {}).get("media_type") or "movie").lower()
        return media_type not in ("episode", "series", "tv")

    async def refresh_ai_classification(self, item_id: str, force: bool = True) -> Dict[str, Dict[str, Any]]:
        """Ask the decision model to classify the item's folder group.

        Each answer is stored as parsed_info["ai_classification"] on the group's
        items. Returns item_id -> classification, or {} when skipped or failed;
        failures are logged and recorded but never interrupt ingest. With
        ``force=False`` (automatic ingest) a folder whose every file already has an
        answer computed over the same number of files is not asked again.
        """
        if self.ai_classifier is None:
            return {}

        # The in-memory queue starts empty after a restart, so a folder reviewed days later may only be
        # partly loaded: bring the item and every persisted sibling in its source folder in first.
        await self.hydrate_item(item_id)
        with self.lock:
            anchor = self.items_by_id.get(item_id)
        if anchor is not None:
            await self._hydrate_source_folder(self._resolve_source_root(anchor))

        with self.lock:
            item = self.items_by_id.get(item_id)
            if item is None or not isinstance(item.best_match, dict) or not item.best_match:
                return {}
            best_match = dict(item.best_match)
            if not self.ai_classifies(best_match):
                return {}
            members = self._ai_group_members(item)
            if not force:
                answers = [(m.parsed_info or {}).get("ai_classification") for m in members]
                if all(isinstance(a, dict) and a.get("group_size") == len(members) for a in answers):
                    return {m.id: a for m, a in zip(members, answers)}

        for member in members:
            if member.media_duration_ms is None:
                member.media_duration_ms = await asyncio.to_thread(models._get_file_duration, member.file_path)

        main_exists, _, main_duration_ms, _ = await asyncio.to_thread(self._scan_movie_folder_state, best_match)
        group = [
            {
                "id": member.id,
                "file_name": member.file_name,
                "file_path": member.file_path,
                "media_duration_ms": member.media_duration_ms,
                "file_size": member.file_size,
                "best_match": dict(member.best_match or {}),
            }
            for member in members
        ]
        group[0]["best_match"] = best_match

        try:
            results = await self.ai_classifier.classify_group(group, main_exists, main_duration_ms)
        except Exception as exc:  # never let the AI break ingest
            logger.warning("AI classification failed", item_id=item_id, error=str(exc))
            await self._record_history_event(item, "ai_classification_failed", {"error": str(exc)})
            return {}

        updated: List[IngressQueueItem] = []
        with self.lock:
            for member in members:
                result = results.get(member.id)
                if result is None:
                    continue
                parsed_info = dict(member.parsed_info or {})
                parsed_info["ai_classification"] = result
                member.parsed_info = parsed_info
                updated.append(member)

        for member in updated:
            await self._persist_queue_item(member)
        await self._record_history_event(
            item,
            "ai_classified",
            {
                "ai_mode": self.ai_classifier.mode,
                "ai_group": {
                    member_id: {"label": r["label"], "confidence": r["confidence"]}
                    for member_id, r in results.items()
                },
            },
        )
        return results

    async def get_ai_agreement_report(self, limit: int = 5000) -> Dict[str, Any]:
        """Compare stored AI labels with the manual corrections made in review.

        Every manual override is a case where the heuristic got it wrong (or the
        user changed their mind), so "agreed" counts corrections the AI had
        already proposed, i.e. clicks assist mode would have saved.
        """
        history = await self.get_processing_history_persisted(limit=limit)
        latest: Dict[str, Dict[str, Any]] = {}
        for event in history:
            if event.get("event") != "classification_updated" or not event.get("classification_override"):
                continue
            latest[str(event.get("item_id"))] = event

        min_confidence = self.ai_classifier.min_confidence if self.ai_classifier else None
        cases: List[Dict[str, Any]] = []
        for event in latest.values():
            ai_label = event.get("ai_label")
            ai_confidence = event.get("ai_confidence")
            if ai_label is None:
                ai = (event.get("parsed_info") or {}).get("ai_classification") or {}
                ai_label, ai_confidence = ai.get("label"), ai.get("confidence")
            cases.append({
                "item_id": event.get("item_id"),
                "file_name": event.get("file_name"),
                "human_label": event.get("classification_override"),
                "ai_label": ai_label,
                "ai_confidence": ai_confidence,
                "agreed": ai_label == event.get("classification_override") if ai_label else None,
            })

        with_ai = [c for c in cases if c["ai_label"]]
        confident = [
            c for c in with_ai
            if min_confidence is not None and (c["ai_confidence"] or 0) >= min_confidence
        ]
        return {
            "manual_corrections": len(cases),
            "corrections_with_ai_label": len(with_ai),
            "ai_agreed": sum(1 for c in with_ai if c["agreed"]),
            "confident_ai_labels": len(confident),
            "confident_ai_agreed": sum(1 for c in confident if c["agreed"]),
            "min_confidence": min_confidence,
            "cases": cases,
        }

    # ------------------------------------------------------------------
    # Content verification (services/content_verifier.py): advisory only
    # ------------------------------------------------------------------

    async def refresh_content_verification(self, item_id: str, force: bool = True) -> Optional[Dict[str, Any]]:
        """Check the item's proposed match against the file itself and store the result.

        The result goes to parsed_info["content_verification"]; status, match and path are never
        touched. Returns the result, or None when the file cannot be checked (gone, not a video,
        unreadable, model down). With ``force=False`` a result computed for the current match is reused.
        """
        if self.content_verifier is None:
            return None
        await self.hydrate_item(item_id)
        with self.lock:
            item = self.items_by_id.get(item_id)
            if item is None:
                return None
            snapshot = item.to_dict()
        stored = (snapshot.get("parsed_info") or {}).get("content_verification")
        if not force and is_current(stored, snapshot):
            return stored
        if not self._is_video_file_path(item.file_path) or not os.path.exists(item.file_path):
            return None
        if not snapshot.get("media_duration_ms"):
            item.media_duration_ms = await asyncio.to_thread(models._get_file_duration, item.file_path)
            snapshot["media_duration_ms"] = item.media_duration_ms

        try:
            result = await self.content_verifier.verify(snapshot)
        except Exception as exc:  # advisory: a failed check must never disturb the queue
            logger.warning("Content verification failed", item_id=item_id, error=str(exc))
            await self._record_history_event(item, "content_verification_failed", {"error": str(exc)})
            return None

        with self.lock:
            # The match may have changed while the file was being read; the result records the one it judged.
            parsed_info = dict(item.parsed_info or {})
            parsed_info["content_verification"] = result
            item.parsed_info = parsed_info
        await self._persist_queue_item(item)
        await self._record_history_event(
            item,
            "content_verified",
            {"content_verdict": result["verdict"], "content_suggested": result.get("suggested")},
        )
        return result

    async def _queue_rows(self, columns: Tuple[Any, ...], where: Any, limit: int) -> List[Any]:
        if self.db_session_factory is None:
            return []
        async with self.db_session_factory() as session:
            return list((await session.execute(select(*columns).where(where).limit(limit))).all())

    async def content_verify_candidates(self, limit: int, exclude: Optional[Set[str]] = None) -> List[str]:
        """Review items to check next: no current result, and the file still exists.

        Films and unknowns with a match first, then those without, then episodes. Queue rows
        outlive files that were moved by hand, so every path is tested on disk.
        """
        exclude = exclude or set()
        rows: List[Dict[str, Any]] = []
        try:
            for row_id, path, parsed_info, best_match in await self._queue_rows(
                (DBIngressQueueItem.id, DBIngressQueueItem.file_path, DBIngressQueueItem.parsed_info,
                 DBIngressQueueItem.best_match),
                DBIngressQueueItem.status == QUEUE_NEEDS_REVIEW,
                5000,
            ):
                rows.append({"id": str(row_id), "file_path": str(path), "parsed_info": parsed_info or {},
                             "best_match": best_match or {}})
        except Exception as exc:
            logger.warning("Could not list content verification candidates", error=str(exc))
        with self.lock:
            # The live item wins: it may hold a result or a match the row does not have yet.
            live = {item.id: item.to_dict() for item in self.items_by_id.values()}
        rows = [live.pop(row["id"], row) for row in rows]
        rows.extend(item for item in live.values() if item["status"] == QUEUE_NEEDS_REVIEW)
        rows = [row for row in rows if row.get("status", QUEUE_NEEDS_REVIEW) == QUEUE_NEEDS_REVIEW]

        def order(row: Dict[str, Any]) -> int:
            match = row.get("best_match") or {}
            media_type = str(match.get("media_type") or (row.get("parsed_info") or {}).get("media_type") or "")
            series = media_type.lower() in ("episode", "series", "tv")
            return (2 if series else 0) + (0 if match.get("title") else 1)

        picked: List[str] = []
        for row in sorted(rows, key=order):
            if len(picked) >= limit:
                break
            if row["id"] in exclude or is_current((row.get("parsed_info") or {}).get("content_verification"), row):
                continue
            if not self._is_video_file_path(row["file_path"]):
                continue
            if await asyncio.to_thread(os.path.exists, row["file_path"]):
                picked.append(row["id"])
        return picked

    async def get_content_verify_report(self) -> Dict[str, Any]:
        """Verdicts so far, and how each compares with what a reviewer later did.

        "kept" means the item was completed with the match that was judged; "changed" means the
        match is different now. A veto on a kept match is a false alarm; a confirm on a changed
        one is a miss.
        """
        rows = await self._queue_rows(
            (DBIngressQueueItem.id, DBIngressQueueItem.file_name, DBIngressQueueItem.status,
             DBIngressQueueItem.parsed_info, DBIngressQueueItem.best_match),
            DBIngressQueueItem.parsed_info.has_key("content_verification"),  # noqa: W601 (JSONB operator)
            20000,
        )
        verdicts: Dict[str, Dict[str, int]] = {}
        cases: List[Dict[str, Any]] = []
        for row_id, file_name, status, parsed_info, best_match in rows:
            result = (parsed_info or {}).get("content_verification") or {}
            verdict = result.get("verdict")
            if not verdict:
                continue
            current = claim_of({"best_match": best_match or {}, "parsed_info": parsed_info or {}})
            if current != result.get("claim"):
                outcome = "changed"
            elif status == QUEUE_COMPLETED:
                outcome = "kept"
            else:
                outcome = "open"
            bucket = verdicts.setdefault(verdict, {"total": 0, "kept": 0, "changed": 0, "open": 0})
            bucket["total"] += 1
            bucket[outcome] += 1
            if outcome != "open" or verdict in ("veto", "suggest"):
                cases.append({
                    "item_id": str(row_id), "file_name": file_name, "status": status, "verdict": verdict,
                    "outcome": outcome, "claim": result.get("claim"), "current": current,
                    "suggested": result.get("suggested"), "evidence": result.get("evidence"),
                })
        return {"verified": sum(b["total"] for b in verdicts.values()), "verdicts": verdicts, "cases": cases[:500]}
