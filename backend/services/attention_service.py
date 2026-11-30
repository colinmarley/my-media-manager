"""
The To-Do (attention) list: which files and titles need a person.

Kinds, in display order:

- ``needs_assignment`` — ingest queue items held for review or failed, and
  library files linked to no title;
- ``needs_rename`` — linked main / version / episode files whose path is not
  the canonical one (tolerant comparison, :mod:`services.canonical_path`) and
  title folders that are not canonical;
- ``needs_review`` — files a person flagged, low-confidence automatic
  assignments, unconfirmed extras, and files an ingest step put somewhere
  other than planned;
- ``possible_duplicate`` — two main features in one title folder (latest
  scan), and discs entered twice: the same barcode, or the same title, format
  and disc number, on different releases (see :func:`build_possible_duplicate`);
- ``missing_file`` — rows whose file is gone (``is_available`` false);
- ``no_disc_link`` — titles with linked discs whose main files name no disc;
- ``missing_episodes`` — one item per series with aired episodes that have no
  file (specials not counted; see :func:`build_missing_episodes`);
- ``name_check`` — what the last "Check names" run (the compliance scan) found
  in each library folder and a rename item does not already cover: folder and
  episode names, specials and extras in the wrong folder (listed, not in the
  badge total);
- ``unprobed`` — library files without technical metadata (or whose probe failed);
- ``upgrade_candidate`` — titles whose files are all standard definition while
  a Blu-ray / 4K / HD DVD of them is owned and not ripped (listed, not in the
  badge total; see :func:`build_upgrade_candidate`);
- ``unripped_disc`` — discs no file came from (listed, not in the badge total).

The builders (``build_*``) are pure functions over rows (ORM objects or
anything with the same attributes) collected in :class:`AttentionInputs`, so
they are tested without a database. :func:`load_inputs` reads everything they
need straight from the database (not from the in-memory queue service), and
:func:`collect_items` runs them and applies dismissals.

Each item is a dict with the keys in :data:`ITEM_KEYS`. ``file`` (the file DTO)
is filled in by :func:`attach_file_dtos` for the page being returned.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from services import canonical_path, media_file_index, release_coverage
from services.canonical_path import TitleIdentity

NEEDS_ASSIGNMENT = "needs_assignment"
NEEDS_RENAME = "needs_rename"
NEEDS_REVIEW = "needs_review"
MISSING_FILE = "missing_file"
NO_DISC_LINK = "no_disc_link"
NAME_CHECK = "name_check"
UNPROBED = "unprobed"
UNRIPPED_DISC = "unripped_disc"
MISSING_EPISODES = "missing_episodes"
UPGRADE_CANDIDATE = "upgrade_candidate"
POSSIBLE_DUPLICATE = "possible_duplicate"

KINDS = (
    NEEDS_ASSIGNMENT, NEEDS_RENAME, NEEDS_REVIEW, POSSIBLE_DUPLICATE, MISSING_FILE, NO_DISC_LINK, MISSING_EPISODES,
    NAME_CHECK, UNPROBED, UPGRADE_CANDIDATE, UNRIPPED_DISC,
)
# Listed, but left out of the badge total.
EXCLUDED_FROM_TOTAL = (UNRIPPED_DISC, UNPROBED, NAME_CHECK, UPGRADE_CANDIDATE)

SUBJECT_FILE = "media_file"
SUBJECT_QUEUE = "queue_item"
SUBJECT_DISC = "disc"
SUBJECT_TITLE = "title"
SUBJECT_FINDING = "finding"
SUBJECT_TYPES = (SUBJECT_FILE, SUBJECT_QUEUE, SUBJECT_DISC, SUBJECT_TITLE, SUBJECT_FINDING)

SEVERITY_RANK = {"high": 0, "medium": 1, "low": 2}

QUEUE_STATUSES = ("needs_review", "failed")
NAMING_FINDING_TYPES = ("naming_mismatch", "season_folder_naming_mismatch", "episode_naming_mismatch")
WRONG_FOLDER_FINDING_TYPES = ("specials_misplaced", "misplaced_special_feature")
NAME_CHECK_FINDING_TYPES = NAMING_FINDING_TYPES + WRONG_FOLDER_FINDING_TYPES + ("unknown_episode_pattern",)
DUPLICATE_FINDING_TYPE = "duplicate_main_feature"
# In an item's ``reasons`` when its finding has a rename or move the app can carry out.
REASON_HAS_FIX = "has_fix"

ITEM_KEYS = (
    "id", "kind", "subjectType", "subjectId", "title", "detail", "severity",
    "mediaType", "mediaId", "mediaTitle", "filePath", "relativePath", "current", "expected",
    "queueItemId", "discId", "file", "createdAt", "dismissible",
    # Additive context.
    "catalogType", "fingerprint", "reasons", "queue",
    # missing_episodes only: [{seasonNumber, missing, aired}] for the seasons still counted.
    "seasons",
    # possible_duplicate disc items only: the discs that look like copies of each other.
    "discIds",
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: Any) -> Optional[str]:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.isoformat()
    return value if isinstance(value, str) else None


def item_id(kind: str, subject_type: str, subject_id: Any) -> str:
    return f"{kind}:{subject_type}:{subject_id}"


def _norm(path: Any) -> str:
    return media_file_index.normalize_path(path)


def _basename(path: Any) -> str:
    text = _norm(path)
    return text.rsplit("/", 1)[-1] if text else ""


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------

@dataclass
class TitleInfo:
    identity: TitleIdentity
    media_type: str  # the web UI's route type (movie / series / documentary / ...)

    @property
    def kind(self) -> str:
        return self.identity.kind

    @property
    def id(self) -> str:
        return self.identity.id

    @property
    def title(self) -> str:
        return self.identity.title


@dataclass(frozen=True)
class EpisodeRow:
    series_id: str
    season_number: Optional[int]
    episode_number: Optional[int]
    air_date: Optional[str] = None


@dataclass
class AttentionInputs:
    files: List[Any] = field(default_factory=list)  # media_files rows
    titles: Dict[Tuple[str, str], TitleInfo] = field(default_factory=dict)  # (kind, id) -> title
    queue_items: List[Any] = field(default_factory=list)  # ingress_queue rows (needs_review / failed)
    assignments: List[Any] = field(default_factory=list)  # media_assignments rows (non-manual)
    extra_files: List[Any] = field(default_factory=list)  # assignment_extra_files rows (unconfirmed)
    operations: List[Any] = field(default_factory=list)  # ingest_operations moves (done, not undone)
    findings: List[Any] = field(default_factory=list)  # open findings of the latest scan of each library folder
    fixable_findings: set = field(default_factory=set)  # ids of findings with a selected rename or move
    discs: List[Any] = field(default_factory=list)
    disc_links: List[Any] = field(default_factory=list)  # disc_media_links rows
    release_contents: List[Any] = field(default_factory=list)  # release_contents rows
    # Release (disc_sets) id -> its barcode: a multi-disc release keeps the barcode there, not on its discs.
    release_barcodes: Dict[str, str] = field(default_factory=dict)
    episode_titles: Dict[Tuple[str, int, int], str] = field(default_factory=dict)
    # Catalogued episodes of series with files: rows with series_id, season_number, episode_number, air_date.
    episodes: List[Any] = field(default_factory=list)
    today: Optional[date] = None  # "aired before today" is judged on this day (default: the real today)
    threshold: int = 80

    # Lookups, built on first use.
    _by_id: Optional[Dict[str, Any]] = None
    _by_path: Optional[Dict[str, Any]] = None
    _rename: Optional[Tuple[List[Dict[str, Any]], set, set]] = None

    def file_by_id(self, file_id: Any) -> Optional[Any]:
        if self._by_id is None:
            self._by_id = {f.id: f for f in self.files}
        return self._by_id.get(file_id)

    def file_by_path(self, path: Any) -> Optional[Any]:
        if self._by_path is None:
            self._by_path = {_norm(f.file_path): f for f in self.files if f.file_path}
        return self._by_path.get(_norm(path))

    def title_of_file(self, row: Any) -> Optional[TitleInfo]:
        if getattr(row, "movie_id", None):
            return self.titles.get(("movie", row.movie_id))
        if getattr(row, "series_id", None):
            return self.titles.get(("series", row.series_id))
        return None


def title_info(kind: str, row: Any) -> TitleInfo:
    from api.media_files import derive_media_type  # the web UI's routing rule

    record = dict(getattr(row, "raw_data", None) or {})
    record["id"] = row.id
    try:
        media_type = derive_media_type(record)
    except Exception:  # pylint: disable=broad-except
        media_type = kind
    if kind == "series":
        media_type = "series"
    elif media_type == "series":
        media_type = "movie"
    return TitleInfo(identity=canonical_path.title_identity(kind, row), media_type=media_type)


# ---------------------------------------------------------------------------
# Items
# ---------------------------------------------------------------------------

def make_item(
    kind: str,
    subject_type: str,
    subject_id: Any,
    *,
    title: str,
    detail: str,
    severity: str,
    fingerprint: Any,
    title_info: Optional[TitleInfo] = None,
    file_row: Any = None,
    file_path: Optional[str] = None,
    relative_path: Optional[str] = None,
    current: Optional[str] = None,
    expected: Optional[str] = None,
    queue_item_id: Optional[str] = None,
    disc_id: Optional[str] = None,
    created_at: Any = None,
    dismissible: bool = True,
    reasons: Optional[List[str]] = None,
    queue: Optional[Dict[str, Any]] = None,
    seasons: Optional[List[Dict[str, int]]] = None,
    disc_ids: Optional[List[str]] = None,
) -> Dict[str, Any]:
    item = {
        "id": item_id(kind, subject_type, subject_id),
        "kind": kind,
        "subjectType": subject_type,
        "subjectId": str(subject_id),
        "title": title,
        "detail": detail,
        "severity": severity,
        "mediaType": title_info.media_type if title_info else None,
        "mediaId": title_info.id if title_info else None,
        "mediaTitle": title_info.title if title_info else None,
        "filePath": file_path if file_path is not None else (getattr(file_row, "file_path", None) if file_row is not None else None),
        "relativePath": relative_path if relative_path is not None else (
            getattr(file_row, "relative_path", None) if file_row is not None else None
        ),
        "current": current,
        "expected": expected,
        "queueItemId": queue_item_id,
        "discId": disc_id if disc_id is not None else (getattr(file_row, "disc_id", None) if file_row is not None else None),
        "file": None,
        "createdAt": _iso(created_at if created_at is not None else getattr(file_row, "created_at", None)),
        "dismissible": dismissible,
        "catalogType": title_info.kind if title_info else None,
        "fingerprint": None if fingerprint is None else str(fingerprint),
        "reasons": list(reasons or []),
        "queue": queue,
        "seasons": seasons,
        "discIds": list(disc_ids) if disc_ids is not None else None,
    }
    if file_row is not None:
        item["_file_row"] = file_row
    return item


def _is_library(row: Any) -> bool:
    return getattr(row, "location", None) == "library"


def _available(row: Any) -> bool:
    return getattr(row, "is_available", None) is not False


# -- needs_assignment ---------------------------------------------------------

def build_needs_assignment(inputs: AttentionInputs) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for q in inputs.queue_items:
        if q.status not in QUEUE_STATUSES:
            continue
        parsed = q.parsed_info if isinstance(q.parsed_info, dict) else {}
        best = q.best_match if isinstance(q.best_match, dict) else {}
        reason = parsed.get("review_reason")
        failed = q.status == "failed"
        match_title = best.get("title")
        if best.get("year") and match_title:
            match_label = f"{match_title} ({best.get('year')})"
        else:
            match_label = match_title
        if failed:
            what = f"Ingest failed: {q.last_error}" if q.last_error else "Ingest failed."
        elif reason:
            what = f"Held for review: {reason}."
        else:
            what = "Held for review."
        fix = (
            f" Confirm '{match_label}' or pick the right title in the Inbox."
            if match_label else " Pick the right title in the Inbox."
        )
        items.append(make_item(
            NEEDS_ASSIGNMENT, SUBJECT_QUEUE, q.id,
            title=f"Assign {q.file_name}",
            detail=(what.rstrip(".") + "." + fix).replace("..", "."),
            severity="high" if failed else "medium",
            fingerprint=f"{q.status}|{_norm(q.file_path)}",
            file_path=q.file_path,
            current=match_label,
            expected=q.proposed_path,
            queue_item_id=q.id,
            created_at=q.queued_at or q.created_at,
            reasons=["queue_failed" if failed else "queue_review"],
            queue={
                "status": q.status,
                "reviewReason": reason,
                "lastError": q.last_error,
                "confidence": q.confidence_score,
                "bestMatchTitle": match_title,
                "bestMatchYear": best.get("year"),
                "bestMatchMediaType": best.get("media_type"),
                "proposedPath": q.proposed_path,
            },
        ))
    for f in inputs.files:
        if not _is_library(f) or not _available(f) or f.movie_id or f.series_id:
            continue
        legacy = bool(getattr(f, "assigned_to_id", None))
        items.append(make_item(
            NEEDS_ASSIGNMENT, SUBJECT_FILE, f.id,
            title=f"Link {f.file_name} to a title",
            detail=(
                "This library file is linked to no catalog title"
                + (" (only a legacy assignment names one)" if legacy else "")
                + ". Assign it to its movie or show, or check the library again if its folder matches one."
            ),
            severity="low" if legacy else "medium",
            fingerprint=f.relative_path or _norm(f.file_path),
            file_row=f,
            reasons=["unlinked_file"],
        ))
    return items


# -- needs_rename -------------------------------------------------------------

def canonical_for(inputs: AttentionInputs, row: Any) -> canonical_path.CanonicalResult:
    """The shared canonical computation, with what the inputs know (title, episode title)."""
    info = inputs.title_of_file(row)
    episode_title = None
    if info is not None and info.kind == "series" and row.season_number is not None and row.episode_number is not None:
        episode_title = inputs.episode_titles.get((info.id, row.season_number, row.episode_number))
    return canonical_path.compute(row, info.identity if info else None, episode_title=episode_title)


def build_needs_rename(inputs: AttentionInputs) -> List[Dict[str, Any]]:
    return list(_rename_items(inputs)[0])


def _rename_items(inputs: AttentionInputs) -> Tuple[List[Dict[str, Any]], set, set]:
    """The rename items, plus the file paths and title folders they cover (computed once per inputs)."""
    if inputs._rename is not None:
        return inputs._rename
    items: List[Dict[str, Any]] = []
    file_paths: set = set()
    folder_paths: set = set()
    titles_flagged: set = set()
    for f in inputs.files:
        if not _is_library(f) or not _available(f) or not (f.movie_id or f.series_id):
            continue
        if f.role not in canonical_path.RENAMABLE_ROLES:
            continue
        result = canonical_for(inputs, f)
        if not result.ok or result.skip_flagging:
            continue
        info = inputs.title_of_file(f)
        rel_parts = result.current_relative.split("/")
        title_folder_rel = "/".join(rel_parts[:2])
        if not result.file_matches:
            target_name = result.target_relative.rsplit("/", 1)[-1]
            detail = f"The file name is not the library's standard name. Rename it to '{target_name}'."
            if not result.folder_matches:
                detail += (
                    f" Its title folder '{result.current_folder}' also differs from "
                    f"'{result.canonical_folder}'; rename the folder separately."
                )
            items.append(make_item(
                NEEDS_RENAME, SUBJECT_FILE, f.id,
                title=f"Rename {f.file_name}",
                detail=detail,
                severity="low" if f.role == "version" else "medium",
                fingerprint=result.current_relative,
                title_info=info,
                file_row=f,
                current=result.current_relative,
                expected=result.target_relative,
                reasons=["file_name"] + ([] if result.folder_matches else ["title_folder"]),
            ))
            file_paths.add(_norm(f.file_path))
            if not result.folder_matches:
                folder_paths.add(title_folder_rel.lower())
        elif not result.folder_matches and info is not None and (info.kind, info.id) not in titles_flagged:
            titles_flagged.add((info.kind, info.id))
            folder_paths.add(title_folder_rel.lower())
            items.append(make_item(
                NEEDS_RENAME, SUBJECT_TITLE, info.id,
                title=f"Rename folder {result.current_folder}",
                detail=(
                    f"The title folder is not the standard '{result.canonical_folder}'. "
                    "Rename the folder (the files inside already follow its name)."
                ),
                severity="low",
                fingerprint=title_folder_rel,
                title_info=info,
                relative_path=title_folder_rel,
                current=result.current_folder,
                expected=result.canonical_folder,
                created_at=getattr(f, "created_at", None),
                reasons=["title_folder"],
            ))
    inputs._rename = (items, file_paths, folder_paths)
    return inputs._rename


def _state_text(state: Any, *keys: str) -> Optional[str]:
    if not isinstance(state, dict):
        return None
    for key in keys:
        value = state.get(key)
        if value:
            return str(value)
    return None


def _library_relative(path: Optional[str]) -> Optional[str]:
    """``path`` from the library folder down; unchanged when it is not inside the library."""
    if not path:
        return None
    from services import storage_paths

    return storage_paths.to_library_relative(path) or path


def _folder_rel(path: Any) -> Optional[str]:
    from services import storage_paths

    rel = storage_paths.to_library_relative(path)
    if not rel:
        return None
    parts = rel.split("/")
    return "/".join(parts[:2]).lower() if len(parts) >= 2 else None


# -- name_check ---------------------------------------------------------------

def _finding_wording(finding: Any, label: str) -> Tuple[str, str]:
    """Title and one-sentence detail for a Check names finding."""
    issue = finding.issue_type
    if issue in ("episode_naming_mismatch", "unknown_episode_pattern"):
        return (
            f"Wrong episode name: {label}",
            "The file name has no season and episode number (like S01E02), so it cannot be matched to an episode.",
        )
    if issue == "season_folder_naming_mismatch":
        return f"Wrong season folder name: {label}", "Season folders are named like 'Season 01'."
    if issue == "specials_misplaced":
        return f"Special in the wrong folder: {label}", "Specials (season 0) belong in a folder called 'Specials'."
    if issue == "misplaced_special_feature":
        return (
            f"Extra in the wrong folder: {label}",
            "This looks like an extra. Extras belong in their own folder inside the title folder.",
        )
    rationale = (finding.rationale or "The name does not follow the standard naming.").rstrip(".") + "."
    return (f"Wrong name: {label}" if label else "Wrong name"), rationale


def build_name_check(inputs: AttentionInputs) -> List[Dict[str, Any]]:
    """Open Check names findings that no rename item already covers."""
    _, file_paths, folder_paths = _rename_items(inputs)
    items: List[Dict[str, Any]] = []
    for finding in inputs.findings:
        if finding.issue_type not in NAME_CHECK_FINDING_TYPES or (finding.status or "open") != "open":
            continue
        if finding.issue_type in NAMING_FINDING_TYPES:
            if finding.file_path:
                if _norm(finding.file_path) in file_paths:
                    continue
            elif finding.folder_path and finding.issue_type == "naming_mismatch":
                if _folder_rel(finding.folder_path) in folder_paths:
                    continue
        row = inputs.file_by_path(finding.file_path) if finding.file_path else None
        info = inputs.title_of_file(row) if row is not None else None
        path = finding.file_path or finding.folder_path
        has_fix = finding.id in inputs.fixable_findings
        title, detail = _finding_wording(finding, _basename(path))
        detail += (
            " The fix button shows the change before it is made."
            if has_fix else " There is no automatic fix: change it on disk, then check names again."
        )
        items.append(make_item(
            NAME_CHECK, SUBJECT_FINDING, finding.id,
            title=title,
            detail=detail,
            severity=finding.severity if finding.severity in SEVERITY_RANK else "low",
            fingerprint=f"{finding.issue_type}|{_norm(path)}",
            title_info=info,
            file_row=row,
            file_path=finding.file_path or finding.folder_path,
            current=_state_text(finding.current_state, "fileName", "seasonFolder", "folderName"),
            expected=(
                _state_text(finding.expected_state, "suggestedFileName", "suggestedFolder")
                or _library_relative(_state_text(finding.expected_state, "location"))
                or _state_text(finding.expected_state, "pattern")
            ),
            created_at=finding.created_at,
            reasons=[finding.issue_type] + ([REASON_HAS_FIX] if has_fix else []),
        ))
    return items


# -- needs_review -------------------------------------------------------------

@dataclass
class _Reason:
    code: str
    title: str
    detail: str
    severity: str
    fingerprint: str
    dismissible: bool = True
    current: Optional[str] = None
    expected: Optional[str] = None
    created_at: Any = None


def build_needs_review(inputs: AttentionInputs) -> List[Dict[str, Any]]:
    per_file: Dict[str, List[_Reason]] = {}
    order: List[str] = []

    def add(file_id: str, reason: _Reason) -> None:
        if file_id not in per_file:
            per_file[file_id] = []
            order.append(file_id)
        per_file[file_id].append(reason)

    items: List[Dict[str, Any]] = []
    for f in inputs.files:
        if getattr(f, "needs_review", None) is True:
            note = getattr(f, "review_note", None)
            add(f.id, _Reason(
                "flagged",
                f"Check {f.file_name}",
                (f"Flagged for review: {note.strip()}" + ("" if note.strip()[-1:] in ".!?" else ".") if note
                 else "Flagged for review.") + " Clear the flag once it has been looked at.",
                "medium",
                f"flagged|{note or ''}",
                dismissible=False,
                created_at=getattr(f, "updated_at", None),
            ))
    for a in inputs.assignments:
        if a.is_manual_assignment or a.confidence is None or a.confidence >= inputs.threshold:
            continue
        if not a.primary_file_id or inputs.file_by_id(a.primary_file_id) is None:
            continue
        add(a.primary_file_id, _Reason(
            "low_confidence",
            "Confirm an automatic match",
            f"It was assigned automatically with confidence {a.confidence} (below {inputs.threshold}). "
            "Check that the title is right, or reassign it.",
            "medium",
            f"low_confidence|{a.id}|{a.confidence}",
            created_at=a.assigned_date or a.created_at,
        ))
    # Duplicate main features are listed under possible_duplicate (build_possible_duplicate).
    for extra in inputs.extra_files:
        if extra.confirmed:
            continue
        if inputs.file_by_id(extra.media_file_id) is None:
            continue
        category = extra.category
        add(extra.media_file_id, _Reason(
            "extra_unconfirmed",
            "Confirm an extra's category",
            (f"The extra was classified as '{category}' but nobody confirmed it." if category
             else "The extra has no category yet.") + " Confirm or change its category.",
            "low",
            f"extra_unconfirmed|{extra.id}|{category or ''}",
            current=category,
            created_at=extra.created_at,
        ))
    for op in inputs.operations:
        if op.op != "move" or op.status != "done" or op.undone_at is not None:
            continue
        if not op.dst or not op.planned_dst or _norm(op.dst) == _norm(op.planned_dst):
            continue
        row = inputs.file_by_path(op.dst)
        if row is None:  # the file has moved on since: nothing left to check
            continue
        add(row.id, _Reason(
            "moved_elsewhere",
            "File was put somewhere unplanned",
            f"Ingest moved it to '{_basename(op.dst)}' instead of the planned '{_basename(op.planned_dst)}' "
            "(something was already there). Check which copy to keep.",
            "medium",
            f"moved_elsewhere|{op.id}|{_norm(op.dst)}",
            current=_norm(op.dst),
            expected=_norm(op.planned_dst),
            created_at=op.executed_at or op.created_at,
        ))

    for file_id in order:
        row = inputs.file_by_id(file_id)
        reasons = per_file[file_id]
        reasons.sort(key=lambda r: SEVERITY_RANK.get(r.severity, 9))
        first = reasons[0]
        detail = " ".join(r.detail for r in reasons)
        title = first.title if len(reasons) == 1 else f"Check {row.file_name} ({len(reasons)} things)"
        with_values = next((r for r in reasons if r.current or r.expected), None)
        items.append(make_item(
            NEEDS_REVIEW, SUBJECT_FILE, file_id,
            title=title,
            detail=detail,
            severity=first.severity,
            fingerprint=";".join(sorted(r.fingerprint for r in reasons)),
            title_info=inputs.title_of_file(row),
            file_row=row,
            current=with_values.current if with_values else None,
            expected=with_values.expected if with_values else None,
            created_at=first.created_at,
            dismissible=all(r.dismissible for r in reasons),
            reasons=[r.code for r in reasons],
        ))
    return items


# -- missing_file / unprobed --------------------------------------------------

def build_missing_file(inputs: AttentionInputs) -> List[Dict[str, Any]]:
    items = []
    for f in inputs.files:
        if f.is_available is not False:
            continue
        since = _iso(getattr(f, "missing_since", None))
        items.append(make_item(
            MISSING_FILE, SUBJECT_FILE, f.id,
            title=f"Missing: {f.file_name}",
            detail=(
                f"The file is no longer at its path{' (since ' + since[:10] + ')' if since else ''}. "
                "Put it back or reconnect the share, or remove the record if it is gone for good."
            ),
            severity="high" if f.role in ("main", "episode") else "medium",
            fingerprint=since or "missing",
            title_info=inputs.title_of_file(f),
            file_row=f,
            created_at=getattr(f, "missing_since", None) or getattr(f, "created_at", None),
            reasons=["missing"],
        ))
    return items


def build_unprobed(inputs: AttentionInputs) -> List[Dict[str, Any]]:
    items = []
    for f in inputs.files:
        if not _is_library(f) or not _available(f):
            continue
        if f.probed_at is not None and not f.probe_error:
            continue
        error = f.probe_error
        items.append(make_item(
            UNPROBED, SUBJECT_FILE, f.id,
            title=f"No technical details for {f.file_name}",
            detail=(
                f"Reading the file's technical details failed: {error}. Check the file is a playable video."
                if error else
                "The file's technical details (codec, resolution, length) have not been read yet. The next library check reads them."
            ),
            severity="low",
            fingerprint=f"error|{error}" if error else "unprobed",
            title_info=inputs.title_of_file(f),
            file_row=f,
            reasons=["probe_failed" if error else "never_probed"],
        ))
    return items


# -- discs --------------------------------------------------------------------

def _disc_titles(inputs: AttentionInputs) -> Dict[Tuple[str, str], List[Any]]:
    """Discs linked to each title: ``disc_media_links``, the legacy
    ``raw_data.mediaId``, and every disc of a release that holds the title
    (``release_contents``)."""
    discs_by_id = {d.id: d for d in inputs.discs}
    linked: Dict[Tuple[str, str], List[Any]] = {}

    def link(key: Tuple[str, str], disc: Any) -> None:
        bucket = linked.setdefault(key, [])
        if disc not in bucket:
            bucket.append(disc)

    for row in inputs.disc_links:
        disc = discs_by_id.get(row.disc_id)
        if disc is None:
            continue
        kind = "series" if row.media_type in ("series", "episode", "tv") else "movie"
        link((kind, row.media_id), disc)
    by_release: Dict[str, List[Any]] = {}
    for disc in inputs.discs:
        if getattr(disc, "set_id", None):
            by_release.setdefault(disc.set_id, []).append(disc)
    for row in inputs.release_contents:
        kind = "series" if row.media_type in ("series", "episode", "tv") else "movie"
        for disc in by_release.get(row.release_id, []):
            link((kind, row.media_id), disc)
    for disc in inputs.discs:
        raw = disc.raw_data if isinstance(disc.raw_data, dict) else {}
        media_id = raw.get("mediaId")
        if not media_id:
            continue
        for kind in ("movie", "series"):
            if (kind, str(media_id)) in inputs.titles:
                link((kind, str(media_id)), disc)
    return linked


def build_no_disc_link(inputs: AttentionInputs) -> List[Dict[str, Any]]:
    linked = _disc_titles(inputs)
    mains: Dict[Tuple[str, str], List[Any]] = {}
    for f in inputs.files:
        if f.is_available is False:
            continue
        if f.movie_id and f.role == "main":
            mains.setdefault(("movie", f.movie_id), []).append(f)
        elif f.series_id and f.role == "episode":
            mains.setdefault(("series", f.series_id), []).append(f)
    items = []
    for key, discs in linked.items():
        info = inputs.titles.get(key)
        files = mains.get(key) or []
        # A file that names a disc or a release is linked. Downloads and tape
        # transfers never came from a disc, so they do not ask for one.
        candidates = [f for f in files if getattr(f, "source_kind", None) not in ("digital", "tape")]
        if info is None or not candidates:
            continue
        if any(f.disc_id or getattr(f, "release_id", None) for f in candidates):
            continue
        discs = sorted(discs, key=lambda d: str(d.title or ""))
        names = ", ".join(str(d.title) for d in discs[:3]) + ("…" if len(discs) > 3 else "")
        what = "episodes name" if key[0] == "series" else "main file names"
        items.append(make_item(
            NO_DISC_LINK, SUBJECT_TITLE, info.id,
            title=f"Link {info.title} to its disc",
            detail=(
                f"{len(discs)} disc{'s' if len(discs) != 1 else ''} ({names}) "
                f"{'are' if len(discs) != 1 else 'is'} linked to this title, but none of its {what} a source disc. "
                "Set the source disc on the file."
            ),
            severity="low",
            fingerprint="|".join(sorted(d.id for d in discs)),
            title_info=info,
            disc_id=discs[0].id,
            expected=names,
            created_at=min((f.created_at for f in files if getattr(f, "created_at", None)), default=None),
            reasons=["no_disc_link"],
        ))
    return items


def build_unripped_disc(inputs: AttentionInputs) -> List[Dict[str, Any]]:
    used = {f.disc_id for f in inputs.files if getattr(f, "disc_id", None)}
    # Releases with files tied to them but to no particular disc: their discs
    # are covered (release_coverage.DISC_COVERED), not waiting to be ripped.
    index = release_coverage.CoverageIndex(discs=inputs.discs, disc_links=inputs.disc_links, files=inputs.files)
    title_of_disc: Dict[str, TitleInfo] = {}
    for key, discs in _disc_titles(inputs).items():
        info = inputs.titles.get(key)
        for disc in discs:
            if info is not None:
                title_of_disc.setdefault(disc.id, info)
    items = []
    for disc in inputs.discs:
        if disc.id in used:
            continue
        # Skipped on purpose (a bonus disc, the DVD of a combo pack), or covered by its release.
        if index.disc_state(disc) != release_coverage.DISC_UNRIPPED:
            continue
        info = title_of_disc.get(disc.id)
        items.append(make_item(
            UNRIPPED_DISC, SUBJECT_DISC, disc.id,
            title=f"{disc.title} has no ripped files",
            detail="No library file is linked to this disc. Rip it, or link the files that came from it.",
            severity="low",
            fingerprint="unripped",
            title_info=info,
            disc_id=disc.id,
            current=disc.format,
            created_at=disc.created_at,
            reasons=["unripped"],
        ))
    return items


# -- missing_episodes ---------------------------------------------------------
#
# Worked out live from the loaded media_files rows and the catalogued episodes,
# with the episode catalogue's own rules (services.episode_sync: a file covers
# its season / episode number and a multi-episode range; an episode is missing
# only once it aired before today). Nothing here reads the stored
# ``episodes.has_file`` flags, so the list cannot lag behind the files.

SPECIALS_SEASON = 0
SEASONS_PREFIX = "seasons:"


def season_set(fingerprint: Any) -> Set[int]:
    """The season numbers in a missing_episodes fingerprint ("seasons:1,3")."""
    text = str(fingerprint or "")
    if not text.startswith(SEASONS_PREFIX):
        return set()
    out: Set[int] = set()
    for part in text[len(SEASONS_PREFIX):].split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            out.add(int(part))
    return out


def seasons_fingerprint(seasons: Iterable[int]) -> str:
    return SEASONS_PREFIX + ",".join(str(n) for n in sorted(set(seasons)))


def _episodes_word(n: int) -> str:
    return "episode" if n == 1 else "episodes"


def _join(parts: List[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def missing_episodes_item(info: TitleInfo, counts: Dict[int, Tuple[int, int]], fingerprint: str) -> Optional[Dict[str, Any]]:
    """The item for a series from ``{season: (aired, missing)}``; None when nothing is missing."""
    affected = sorted(n for n, (_, missing) in counts.items() if missing > 0)
    if not affected:
        return None
    missing_total = sum(counts[n][1] for n in counts)
    aired_total = sum(counts[n][0] for n in counts)
    where = _join([f"season {n} ({counts[n][1]} of {counts[n][0]})" for n in affected])
    return make_item(
        MISSING_EPISODES, SUBJECT_TITLE, info.id,
        title=f"Missing {missing_total} of {aired_total} {_episodes_word(aired_total)}",
        detail=(
            f"Missing from {where}. Specials and episodes that have not aired yet are not counted. "
            "Find the files, or dismiss this if you are not collecting them."
        ),
        severity="low",
        fingerprint=fingerprint,
        title_info=info,
        reasons=["missing_episodes"],
        seasons=[{"seasonNumber": n, "missing": counts[n][1], "aired": counts[n][0]} for n in affected],
    ) | {"_season_counts": dict(counts), "_info": info}


def build_missing_episodes(inputs: AttentionInputs) -> List[Dict[str, Any]]:
    """One item per series with aired, numbered episodes that no available episode file covers.

    A series with no episodes catalogued (never fetched) or with no episode
    file at all gives no item: the first is "not fetched", the second is a
    show the library does not hold (an unripped disc, if anything).
    """
    from services.episode_sync import covered_episodes, episode_state, today

    on = inputs.today or today()
    have: Dict[str, Set[Tuple[int, int]]] = {}
    for f in inputs.files:
        if not f.series_id or f.role != "episode" or not _available(f):
            continue
        if f.season_number is None or f.episode_number is None:
            continue
        bucket = have.setdefault(f.series_id, set())
        for number in covered_episodes(f.episode_number, f.episode_end_number):
            bucket.add((f.season_number, number))

    counts: Dict[str, Dict[int, List[int]]] = {}  # series -> season -> [aired, missing]
    for ep in inputs.episodes:
        owned = have.get(ep.series_id)
        if owned is None or ep.season_number is None or ep.episode_number is None:
            continue
        if ep.season_number == SPECIALS_SEASON:
            continue  # people rarely own specials; the Episodes tab still lists them
        state = episode_state((ep.season_number, ep.episode_number) in owned, ep.air_date, on)
        if state == "upcoming":
            continue
        entry = counts.setdefault(ep.series_id, {}).setdefault(ep.season_number, [0, 0])
        entry[0] += 1
        if state == "missing":
            entry[1] += 1

    items = []
    for series_id, seasons in counts.items():
        info = inputs.titles.get(("series", series_id))
        if info is None:
            continue
        frozen = {n: (aired, missing) for n, (aired, missing) in seasons.items()}
        affected = [n for n, (_, missing) in frozen.items() if missing > 0]
        item = missing_episodes_item(info, frozen, seasons_fingerprint(affected))
        if item is not None:
            items.append(item)
    return items


def narrow_missing_episodes(item: Dict[str, Any], ignored: Set[int]) -> Optional[Dict[str, Any]]:
    """The item without the seasons a person said they do not collect; None when nothing is left."""
    counts = {n: c for n, c in (item.get("_season_counts") or {}).items() if n not in ignored}
    info = item.get("_info")
    if info is None:
        return None
    narrowed = missing_episodes_item(info, counts, item["fingerprint"])
    if narrowed is not None:
        narrowed["reasons"] = narrowed["reasons"] + ["seasons_dismissed"]
    return narrowed


# -- upgrade_candidate --------------------------------------------------------
#
# Conservative on purpose. A title (or the season a disc holds) is a candidate
# only when every one of its counted files has been probed and is standard
# definition (height 576 or less and narrower than 1100: release_coverage's SD
# tier, which also keeps a cropped 1280x534 HD rip out), and a disc of it is
# Blu-ray / 4K / HD DVD (release_coverage.format_tier), meant to be ripped
# (not ``rip_intent == "skip"``, not a bonus disc) and named by no file.

SD_MAX_HEIGHT = 576
HIGHER_TIERS = (release_coverage.TIER_HD, release_coverage.TIER_UHD)


def disc_format_label(disc_format: Any) -> str:
    tier = release_coverage.format_tier(disc_format)
    if tier == release_coverage.TIER_UHD:
        return "4K Blu-ray"
    text = str(disc_format or "").lower().replace("-", " ").replace("_", " ")
    return "HD DVD" if "hd dvd" in text else "Blu-ray"


def _is_sd(row: Any) -> Optional[bool]:
    """True for a standard-definition file, False for HD or better, None when its resolution is unknown."""
    tier = release_coverage.file_tier(row)
    if tier is None:
        return None
    return tier == release_coverage.TIER_SD and (getattr(row, "height", None) or 0) <= SD_MAX_HEIGHT


def _upgrade_scope_files(index: Any, target: Any) -> List[Any]:
    roles = ("main", "version") if target.media_type == "movie" else ("episode",)
    return [
        f for f in index.files_by_title.get(target.title_key, [])
        if getattr(f, "role", None) in roles and target.holds(f)
    ]


def build_upgrade_candidate(inputs: AttentionInputs) -> List[Dict[str, Any]]:
    index = release_coverage.CoverageIndex(discs=inputs.discs, disc_links=inputs.disc_links, files=inputs.files)
    named = {f.disc_id for f in inputs.files if getattr(f, "disc_id", None)}  # missing files count: it was ripped
    by_release: Dict[str, List[Any]] = {}
    for content in inputs.release_contents:
        target = release_coverage._target(content)  # pylint: disable=protected-access
        if target is not None:
            by_release.setdefault(content.release_id, []).append(target)

    found: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for disc in inputs.discs:
        if release_coverage.format_tier(disc.format) not in HIGHER_TIERS:
            continue
        if disc.id in named or getattr(disc, "rip_intent", None) == "skip" or getattr(disc, "content_role", None) == "bonus":
            continue
        targets = index.disc_targets.get(disc.id) or by_release.get(getattr(disc, "set_id", None) or "", [])
        for target in targets:
            info = inputs.titles.get(target.title_key)
            files = _upgrade_scope_files(index, target)
            if info is None or not files:
                continue
            verdicts = [_is_sd(f) for f in files]
            if not all(v is True for v in verdicts):
                continue  # an HD file, or one not probed yet (the unprobed kind lists it)
            entry = found.setdefault(target.title_key, {"info": info, "discs": [], "seasons": set(), "files": {}})
            if disc not in entry["discs"]:
                entry["discs"].append(disc)
            if target.media_type == "series" and target.season_number is not None:
                entry["seasons"].add(target.season_number)
            elif target.media_type == "series":
                entry["seasons"].add(None)
            for f in files:
                entry["files"][f.id] = f

    items = []
    for key, entry in found.items():
        info, discs = entry["info"], sorted(entry["discs"], key=lambda d: str(d.title or ""))
        files = list(entry["files"].values())
        labels = sorted({disc_format_label(d.format) for d in discs}, key=lambda s: (s != "4K Blu-ray", s))
        label = " and ".join(labels)
        seasons = sorted(n for n in entry["seasons"] if n is not None)
        if key[0] == "series" and seasons and None not in entry["seasons"]:
            what = ("season " if len(seasons) == 1 else "seasons ") + _join([str(n) for n in seasons])
            subject = f"You own {what} on {label}"
        else:
            subject = f"You own this on {label}"
        plural = len(files) != 1
        names = ", ".join(str(d.title) for d in discs[:3]) + ("…" if len(discs) > 3 else "")
        heights = sorted({f.height for f in files if getattr(f, "height", None)})
        items.append(make_item(
            UPGRADE_CANDIDATE, SUBJECT_TITLE, info.id,
            title=f"{subject}, but the {'files are' if plural else 'file is'} DVD quality",
            detail=(
                f"{'These discs are' if len(discs) != 1 else 'This disc is'} not ripped yet: {names}. "
                f"Rip {'them' if len(discs) != 1 else 'it'} for a sharper copy, or dismiss this to keep what you have."
            ),
            severity="low",
            fingerprint="|".join(sorted(d.id for d in discs)),
            title_info=info,
            disc_id=discs[0].id,
            current=f"{heights[-1]}p" if heights else None,
            expected=names,
            created_at=min((d.created_at for d in discs if getattr(d, "created_at", None)), default=None),
            reasons=["upgrade"] + (["uhd"] if "4K Blu-ray" in labels else []),
        ))
    return items


# -- possible_duplicate -------------------------------------------------------
#
# Two kinds of "you have this twice": the name check's two main features in
# one title folder (a finding of the latest scan), and a disc catalogued twice.
# Discs count as copies of each other only across releases (the discs of one
# box are not duplicates), so each release takes part with one disc.

def _title_in_folder(inputs: AttentionInputs, folder: Any) -> Optional[TitleInfo]:
    """The title of a library file inside ``folder``, for a finding that names no file."""
    prefix = _norm(folder).rstrip("/").lower()
    if not prefix:
        return None
    for f in inputs.files:
        path = _norm(f.file_path).lower()
        if path.startswith(prefix + "/"):
            info = inputs.title_of_file(f)
            if info is not None:
                return info
    return None


def _duplicate_main_items(inputs: AttentionInputs) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for finding in inputs.findings:
        if finding.issue_type != DUPLICATE_FINDING_TYPE or (finding.status or "open") != "open":
            continue
        state = finding.current_state if isinstance(finding.current_state, dict) else {}
        primary, secondary = state.get("primaryCandidate"), state.get("secondaryCandidate")
        row = inputs.file_by_path(finding.file_path) if finding.file_path else None
        info = inputs.title_of_file(row) if row is not None else None
        if info is None:
            info = _title_in_folder(inputs, finding.folder_path)
        has_fix = finding.id in inputs.fixable_findings
        what = (
            f"'{primary}' and '{secondary}' look like two copies of the main feature."
            if primary and secondary else
            "Two similarly sized main-feature files are in this folder."
        )
        path = finding.file_path or finding.folder_path
        items.append(make_item(
            POSSIBLE_DUPLICATE, SUBJECT_FINDING, finding.id,
            title=f"Two main features: {info.title}" if info else "Two main features in one folder",
            detail=what + " Keep one, or label the other as a version."
            + (" The fix button shows the change before it is made." if has_fix else ""),
            severity="high",
            fingerprint=f"{DUPLICATE_FINDING_TYPE}|{_norm(path)}",
            title_info=info,
            file_row=row,
            file_path=path,
            current=secondary,
            expected=primary,
            created_at=finding.created_at,
            reasons=[DUPLICATE_FINDING_TYPE] + ([REASON_HAS_FIX] if has_fix else []),
        ))
    return items


def _disc_barcode(inputs: AttentionInputs, disc: Any) -> str:
    code = str(getattr(disc, "barcode", None) or "").strip()
    if not code and getattr(disc, "set_id", None):
        code = str(inputs.release_barcodes.get(disc.set_id) or "").strip()
    return code


def _one_per_release(discs: List[Any]) -> List[Any]:
    """One disc per release (its lowest disc number), oldest entry first."""
    picked: Dict[str, Any] = {}
    for disc in sorted(discs, key=lambda d: (d.disc_number is None, d.disc_number or 0, str(d.id))):
        picked.setdefault(getattr(disc, "set_id", None) or f"disc:{disc.id}", disc)
    return sorted(picked.values(), key=lambda d: (_iso(getattr(d, "created_at", None)) or "", str(d.id)))


def _disc_label(disc: Any) -> str:
    where = (
        f"{disc.storage_type} {disc.storage_id}"
        if getattr(disc, "storage_type", None) and getattr(disc, "storage_id", None) else "no location"
    )
    return f"'{disc.title}' ({', '.join(p for p in (disc.format, where) if p)})"


def _norm_title(value: Any) -> str:
    return " ".join(str(value or "").lower().split())


def _duplicate_disc_items(inputs: AttentionInputs) -> List[Dict[str, Any]]:
    by_barcode: Dict[str, List[Any]] = {}
    by_title: Dict[Tuple[str, str, Optional[int]], List[Any]] = {}
    for disc in inputs.discs:
        code = _disc_barcode(inputs, disc)
        if code:
            by_barcode.setdefault(code, []).append(disc)
        title = _norm_title(disc.title)
        if title and title != "untitled":
            by_title.setdefault((title, str(disc.format or "").strip().upper(), disc.disc_number), []).append(disc)

    title_of_disc: Dict[str, TitleInfo] = {}
    for key, discs in _disc_titles(inputs).items():
        info = inputs.titles.get(key)
        for disc in discs:
            if info is not None:
                title_of_disc.setdefault(disc.id, info)

    items: List[Dict[str, Any]] = []
    covered: List[Set[str]] = []

    def emit(copies: List[Any], reason: str, fingerprint: str, detail: str) -> None:
        ids = [str(d.id) for d in copies]
        covered.append(set(ids))
        info = next((title_of_disc[i] for i in ids if i in title_of_disc), None)
        items.append(make_item(
            POSSIBLE_DUPLICATE, SUBJECT_DISC, "+".join(sorted(ids)),
            title=f"{copies[0].title} is in the catalog " + ("twice" if len(copies) == 2 else f"{len(copies)} times"),
            detail=detail + " If you own only one, delete the extra entry; if you own more than one copy, dismiss this.",
            severity="low",
            fingerprint=fingerprint,
            title_info=info,
            disc_id=ids[0],
            disc_ids=ids,
            created_at=max((d.created_at for d in copies if getattr(d, "created_at", None)), default=None),
            reasons=[reason],
        ))

    for code in sorted(by_barcode):
        copies = _one_per_release(by_barcode[code])
        if len(copies) < 2:
            continue
        listed = _join([_disc_label(d) for d in copies])
        emit(copies, "same_barcode", f"barcode|{code}", f"{len(copies)} discs have the barcode {code}: {listed}.")
    for key in sorted(by_title, key=lambda k: (k[0], k[1], k[2] if k[2] is not None else -1)):
        copies = _one_per_release(by_title[key])
        if len(copies) < 2 or any(set(str(d.id) for d in copies) <= done for done in covered):
            continue
        title, disc_format, number = key
        what = (copies[0].format or "no format") + (f", disc {number}" if number is not None else "")
        listed = _join([_disc_label(d) for d in copies])
        emit(
            copies, "same_title_format", f"title|{title}|{disc_format}|{'' if number is None else number}",
            f"{len(copies)} discs have the same title and format ({what}): {listed}.",
        )
    return items


def build_possible_duplicate(inputs: AttentionInputs) -> List[Dict[str, Any]]:
    """Two main features in one folder, and discs catalogued twice (same barcode,
    or same title, format and disc number) on different releases."""
    return _duplicate_main_items(inputs) + _duplicate_disc_items(inputs)


BUILDERS: Dict[str, Callable[[AttentionInputs], List[Dict[str, Any]]]] = {
    POSSIBLE_DUPLICATE: build_possible_duplicate,
    NEEDS_ASSIGNMENT: build_needs_assignment,
    NEEDS_RENAME: build_needs_rename,
    NEEDS_REVIEW: build_needs_review,
    MISSING_FILE: build_missing_file,
    NO_DISC_LINK: build_no_disc_link,
    NAME_CHECK: build_name_check,
    UNPROBED: build_unprobed,
    UNRIPPED_DISC: build_unripped_disc,
    MISSING_EPISODES: build_missing_episodes,
    UPGRADE_CANDIDATE: build_upgrade_candidate,
}


def build_items(inputs: AttentionInputs, kinds: Iterable[str] = KINDS) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for kind in kinds:
        items.extend(BUILDERS[kind](inputs))
    return sort_items(items)


def sort_items(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    order = {kind: i for i, kind in enumerate(KINDS)}
    return sorted(items, key=lambda i: (
        SEVERITY_RANK.get(i["severity"], 9),
        order.get(i["kind"], 99),
        (i.get("mediaTitle") or "").lower(),
        (i.get("title") or "").lower(),
        i["id"],
    ))


# ---------------------------------------------------------------------------
# Dismissals
# ---------------------------------------------------------------------------

def _aware(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return None


def dismissal_applies(dismissal: Any, item: Dict[str, Any], now: datetime) -> bool:
    """Whether a dismissal hides an item: same subject, same fact, not expired."""
    if (dismissal.kind, dismissal.subject_type) != (item["kind"], item["subjectType"]):
        return False
    # A finding gets a new id each time names are checked; the fact it reports (its fingerprint) stays.
    if dismissal.subject_id != item["subjectId"] and item["subjectType"] != SUBJECT_FINDING:
        return False
    if not item.get("dismissible", True):
        return False
    if not dismissal_active(dismissal, now):
        return False
    if item["kind"] == MISSING_EPISODES:
        # "Not collecting these seasons": hidden while every season with a gap
        # is one that was dismissed. A season filling up never brings it back.
        return season_set(item.get("fingerprint")) <= season_set(dismissal.fingerprint)
    return (dismissal.fingerprint or None) == (item.get("fingerprint") or None)


def dismissal_active(dismissal: Any, now: datetime) -> bool:
    """Not expired (a dismissal "until it changes" never expires)."""
    until = _aware(dismissal.dismissed_until)
    return until is None or until > now


def apply_dismissals(items: List[Dict[str, Any]], dismissals: Iterable[Any], now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    moment = now or _now()
    dismissals = list(dismissals)
    by_key = {(d.kind, d.subject_type, d.subject_id): d for d in dismissals}
    by_fact = {(d.kind, d.fingerprint): d for d in dismissals if d.subject_type == SUBJECT_FINDING and d.fingerprint}
    kept = []
    for item in items:
        d = by_key.get((item["kind"], item["subjectType"], item["subjectId"]))
        if d is None and item["subjectType"] == SUBJECT_FINDING:
            d = by_fact.get((item["kind"], item.get("fingerprint")))
        if d is not None and dismissal_applies(d, item, moment):
            continue
        if d is not None and item["kind"] == MISSING_EPISODES and dismissal_active(d, moment):
            # Some seasons were dismissed and another one has a gap now: list only the others.
            item = narrow_missing_episodes(item, season_set(d.fingerprint))
            if item is None:
                continue
        kept.append(item)
    return kept


def summarize(items: List[Dict[str, Any]], now: Optional[datetime] = None) -> Dict[str, Any]:
    counts = {kind: 0 for kind in KINDS}
    for item in items:
        counts[item["kind"]] = counts.get(item["kind"], 0) + 1
    total = sum(n for kind, n in counts.items() if kind not in EXCLUDED_FROM_TOTAL)
    return {"counts": counts, "total": total, "generatedAt": (now or _now()).isoformat()}


def public(item: Dict[str, Any]) -> Dict[str, Any]:
    return {key: item.get(key) for key in ITEM_KEYS}


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

async def _all(session: Any, stmt: Any) -> List[Any]:
    return list((await session.execute(stmt)).scalars().all())


async def latest_scan_ids(session: Any) -> List[str]:
    """The newest completed scan of each library folder (Movies, TV Shows, ...).

    Each folder is checked by its own scan, so "the latest scan" alone would
    hide every folder but the one checked last.
    """
    from sqlalchemy import select
    from db.models import ComplianceScan

    rows = await _all(
        session,
        select(ComplianceScan).where(ComplianceScan.status == "completed").order_by(ComplianceScan.started_at.desc()),
    )
    newest: Dict[str, str] = {}
    for row in rows:
        newest.setdefault(_norm(row.library_path).rstrip("/").lower(), row.id)
    return list(newest.values())


async def load_inputs(session: Any, *, threshold: Optional[int] = None) -> AttentionInputs:
    """Everything the builders need, read from the database."""
    from sqlalchemy import select
    from config.settings import settings
    from db.models import (
        AssignmentExtraFile,
        ComplianceAction,
        ComplianceFinding,
        Disc,
        DiscMediaLink,
        DiscSet,
        Episode,
        IngestOperation,
        IngressQueueItem,
        MediaAssignment,
        MediaFile,
        Movie,
        ReleaseContent,
        Series,
    )

    inputs = AttentionInputs(threshold=threshold if threshold is not None else settings.ingress_auto_assign_threshold)
    inputs.files = await _all(session, select(MediaFile))
    for kind, model in (("movie", Movie), ("series", Series)):
        for row in await _all(session, select(model)):
            inputs.titles[(kind, row.id)] = title_info(kind, row)
    inputs.queue_items = await _all(
        session, select(IngressQueueItem).where(
            IngressQueueItem.status.in_(QUEUE_STATUSES),
            IngressQueueItem.file_missing_since.is_(None),
        )
    )
    inputs.assignments = await _all(
        session,
        select(MediaAssignment).where(
            MediaAssignment.is_manual_assignment.isnot(True),
            MediaAssignment.confidence < inputs.threshold,
        ),
    )
    inputs.extra_files = await _all(
        session, select(AssignmentExtraFile).where(AssignmentExtraFile.confirmed.isnot(True))
    )
    inputs.operations = await _all(
        session,
        select(IngestOperation).where(
            IngestOperation.op == "move",
            IngestOperation.status == "done",
            IngestOperation.undone_at.is_(None),
        ),
    )
    scan_ids = await latest_scan_ids(session)
    if scan_ids:
        inputs.findings = await _all(
            session,
            select(ComplianceFinding).where(
                ComplianceFinding.scan_id.in_(scan_ids),
                ComplianceFinding.status == "open",
                ComplianceFinding.issue_type.in_(NAME_CHECK_FINDING_TYPES + (DUPLICATE_FINDING_TYPE,)),
            ),
        )
        finding_ids = {f.id for f in inputs.findings}
        actions = await _all(
            session,
            select(ComplianceAction).where(
                ComplianceAction.selected.is_(True),
                ComplianceAction.action_type.in_(("rename", "move")),
            ),
        ) if finding_ids else []
        inputs.fixable_findings = {
            a.finding_id for a in actions
            if a.finding_id in finding_ids and a.source_path and a.target_path
            and _norm(a.source_path) != _norm(a.target_path)
        }
    inputs.discs = await _all(session, select(Disc))
    inputs.disc_links = await _all(session, select(DiscMediaLink))
    inputs.release_contents = await _all(session, select(ReleaseContent))
    inputs.release_barcodes = {
        r[0]: r[1] for r in (await session.execute(
            select(DiscSet.id, DiscSet.barcode).where(DiscSet.barcode.isnot(None), DiscSet.barcode != "")
        )).all()
    }
    series_ids = sorted({f.series_id for f in inputs.files if f.series_id})
    if series_ids:
        # One query serves both the rename titles and missing_episodes.
        rows = (await session.execute(
            select(Episode.series_id, Episode.season_number, Episode.episode_number, Episode.title, Episode.air_date)
            .where(Episode.series_id.in_(series_ids))
        )).all()
        inputs.episode_titles = {
            (r[0], r[1], r[2]): r[3] for r in rows if r[3] and r[1] is not None and r[2] is not None
        }
        inputs.episodes = [
            EpisodeRow(series_id=r[0], season_number=r[1], episode_number=r[2], air_date=r[4]) for r in rows
        ]
    return inputs


async def load_dismissals(session: Any) -> List[Any]:
    from sqlalchemy import select
    from db.models import AttentionDismissal

    return await _all(session, select(AttentionDismissal))


async def collect_items(
    session: Any,
    *,
    threshold: Optional[int] = None,
    now: Optional[datetime] = None,
    include_dismissed: bool = False,
) -> List[Dict[str, Any]]:
    """Every open item, dismissals applied."""
    inputs = await load_inputs(session, threshold=threshold)
    items = build_items(inputs)
    if include_dismissed:
        return items
    return apply_dismissals(items, await load_dismissals(session), now)


async def attach_file_dtos(session: Any, items: List[Dict[str, Any]]) -> None:
    """Fill ``file`` (the catalog file DTO) on items whose subject is a file."""
    from sqlalchemy import select
    from api.catalog import _media_file_to_dict
    from db.models import Disc, Tape

    rows = [item.get("_file_row") for item in items if item.get("_file_row") is not None]
    disc_ids = sorted({r.disc_id for r in rows if r.disc_id})
    tape_ids = sorted({r.tape_id for r in rows if r.tape_id})
    discs = {d.id: d for d in await _all(session, select(Disc).where(Disc.id.in_(disc_ids)))} if disc_ids else {}
    tapes = {t.id: t for t in await _all(session, select(Tape).where(Tape.id.in_(tape_ids)))} if tape_ids else {}
    for item in items:
        row = item.get("_file_row")
        if row is not None:
            item["file"] = _media_file_to_dict(row, disc=discs.get(row.disc_id), tape=tapes.get(row.tape_id))


# ---------------------------------------------------------------------------
# Summary cache
# ---------------------------------------------------------------------------

SUMMARY_TTL_SECONDS = 60


class SummaryCache:
    """One summary reused for ``ttl_seconds`` (same pattern as
    ``DomainMetricsCollector``); writes that change the list call :meth:`invalidate`."""

    def __init__(self, ttl_seconds: int = SUMMARY_TTL_SECONDS, clock: Callable[[], float] = time.monotonic):
        self.ttl_seconds = ttl_seconds
        self._clock = clock
        self._value: Optional[Dict[str, Any]] = None
        self._sampled_at: Optional[float] = None
        self._lock = asyncio.Lock()
        self.builds = 0

    def is_stale(self) -> bool:
        return self._sampled_at is None or (self._clock() - self._sampled_at) >= self.ttl_seconds

    def invalidate(self) -> None:
        self._value = None
        self._sampled_at = None

    async def get(self, build: Callable[[], Any]) -> Dict[str, Any]:
        if not self.is_stale() and self._value is not None:
            return self._value
        async with self._lock:
            if not self.is_stale() and self._value is not None:
                return self._value
            value = await build()
            self.builds += 1
            self._value = value
            self._sampled_at = self._clock()
            return value


summary_cache = SummaryCache()


def invalidate_summary() -> None:
    summary_cache.invalidate()
