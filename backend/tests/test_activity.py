"""
The Activity page: entries built from recorded moves and closed Inbox rows, undo
of moves made outside the Inbox, and putting an ignored file back.

The listing and the sweep run real SQL, so those tests need Postgres: set
INGRESS_TRIAGE_TEST_DATABASE_URL (a throwaway ``postgres:16``). The rest run anywhere.
"""

import asyncio
import os
import shutil
import threading
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

from services import activity_service
from services.ingest_operations import (
    OP_MOVE,
    ORIGIN_COMPLIANCE,
    ORIGIN_RENAME,
    STATUS_DONE,
    STATUS_FAILED,
    MoveUndoService,
    OperationLog,
    OperationRecorder,
    UndoError,
)
from services.ingress_queue_service import (
    IngressQueueService,
    QUEUE_DISMISSED,
    QUEUE_IGNORED,
    QUEUE_NEEDS_REVIEW,
    QUEUE_PENDING,
)

TEST_DB_URL = os.environ.get("INGRESS_TRIAGE_TEST_DATABASE_URL")
integration = pytest.mark.skipif(not TEST_DB_URL, reason="INGRESS_TRIAGE_TEST_DATABASE_URL not set")
T0 = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)


def _op(op_id, src, dst, minutes=0, **fields):
    values = dict(
        id=op_id, queue_item_id=None, assignment_id=None, batch_id=None, origin=None, op=OP_MOVE,
        src=src, dst=dst, planned_dst=dst, size_before=1, status=STATUS_DONE, error=None,
        executed_at=T0 + timedelta(minutes=minutes), undone_at=None, created_at=T0 + timedelta(minutes=minutes),
    )
    values.update(fields)
    return SimpleNamespace(**values)


# ---------------------------------------------------------------------------
# entries
# ---------------------------------------------------------------------------

def test_entry_ids_round_trip_and_reject_anything_else():
    assert activity_service.parse_entry_id("item:q1") == ("item", "q1")
    assert activity_service.parse_entry_id("batch:a:b") == ("batch", "a:b")
    for bad in ("", "q1", "file:q1", "item:"):
        with pytest.raises(ValueError):
            activity_service.parse_entry_id(bad)


def test_moves_are_grouped_by_inbox_item_then_batch_then_single_row():
    entries = activity_service._move_entries([
        _op("m1", "/in/a.mkv", "/lib/A/a.mkv", 0, queue_item_id="q1"),
        _op("m2", "/in/a.srt", "/lib/A/a.srt", 1, queue_item_id="q1"),
        _op("r1", "/lib/B/b.mkv", "/lib/B/B (2001).mkv", 2, batch_id="b1", origin=ORIGIN_RENAME),
        _op("r2", "/lib/B/b.nfo", "/lib/B/B (2001).nfo", 2, batch_id="b1", origin=ORIGIN_RENAME),
        _op("c1", "/lib/C/c.mkv", "/lib/C/C.mkv", 3, batch_id="b2", origin=ORIGIN_COMPLIANCE),
        _op("old", "/lib/D/d.mkv", "/lib/D/D.mkv", 4),
    ])
    by_id = {entry["id"]: entry for entry in entries}

    assert set(by_id) == {"item:q1", "batch:b1", "batch:b2", "op:old"}
    assert by_id["item:q1"]["kind"] == "filed" and by_id["item:q1"]["fileCount"] == 2
    assert by_id["batch:b1"]["kind"] == "renamed" and by_id["batch:b1"]["name"] == "B (2001).mkv"
    assert by_id["batch:b2"]["kind"] == "fixed"
    assert by_id["op:old"]["kind"] == "renamed"
    assert all(entry["state"] == "done" and entry["canUndo"] for entry in entries)


def test_an_undone_or_failed_change_cannot_be_undone():
    entries = {
        entry["id"]: entry
        for entry in activity_service._move_entries([
            _op("u", "/a", "/b", 0, undone_at=T0 + timedelta(hours=1)),
            _op("f", "/c", "/d", 1, status=STATUS_FAILED, error="disk full", executed_at=None),
        ])
    }
    assert entries["op:u"]["state"] == "undone" and not entries["op:u"]["canUndo"]
    assert entries["op:u"]["undoneAt"] is not None
    assert entries["op:f"]["state"] == "failed" and entries["op:f"]["error"] == "disk full"
    assert not entries["op:f"]["canUndo"]


def test_a_file_moved_again_must_have_the_later_move_undone_first():
    entries = {
        entry["id"]: entry
        for entry in activity_service._move_entries([
            _op("m1", "/in/a.mkv", "/lib/A/a.mkv", 0, queue_item_id="q1"),
            _op("r1", "/lib/A/a.mkv", "/lib/A/A (1999).mkv", 5, batch_id="b1"),
        ])
    }
    assert not entries["item:q1"]["canUndo"]
    assert entries["item:q1"]["blockedReason"] == activity_service.MOVED_AGAIN
    assert entries["batch:b1"]["canUndo"]

    # Once the later move is undone the first one is free again.
    entries = {
        entry["id"]: entry
        for entry in activity_service._move_entries([
            _op("m1", "/in/a.mkv", "/lib/A/a.mkv", 0, queue_item_id="q1"),
            _op("r1", "/lib/A/a.mkv", "/lib/A/A (1999).mkv", 5, batch_id="b1", undone_at=T0 + timedelta(hours=1)),
        ])
    }
    assert entries["item:q1"]["canUndo"]


# ---------------------------------------------------------------------------
# undo of a rename
# ---------------------------------------------------------------------------

class _Files:
    def move_file(self, src, dst, merge_contents=False):
        shutil.move(src, dst)
        return {"success": True}


class _FakeSession:
    def __init__(self, rows):
        self.rows = rows

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, _model, row_id):
        return self.rows.get(row_id)

    async def commit(self):
        return None


def _undo_service(operations):
    rows = {op.id: op for op in operations}
    service = MoveUndoService(lambda: _FakeSession(rows), _Files())

    async def _rows(batch_id, operation_id):
        return [
            OperationLog._as_dict(op) for op in operations
            if (batch_id and op.batch_id == batch_id) or (operation_id and op.id == operation_id)
        ]

    service._rows = _rows
    service._restore_rows = AsyncMock()
    return service


def _renamed(tmp_path):
    folder = tmp_path / "Movie (1999)"
    folder.mkdir()
    (folder / "Movie (1999).mkv").write_bytes(b"video")
    (folder / "Movie (1999).nfo").write_bytes(b"nfo")
    return folder, [
        _op("r1", os.fspath(folder / "movie.mkv"), os.fspath(folder / "Movie (1999).mkv"), 0,
            batch_id="b1", size_before=5),
        _op("r2", os.fspath(folder / "movie.nfo"), os.fspath(folder / "Movie (1999).nfo"), 0,
            batch_id="b1", size_before=3),
    ]


def test_undoing_a_rename_moves_the_file_and_its_sidecars_back(tmp_path):
    folder, operations = _renamed(tmp_path)
    service = _undo_service(operations)

    result = asyncio.run(service.undo(batch_id="b1"))

    assert result["success"] and result["filesRestored"] == 2
    assert sorted(os.listdir(folder)) == ["movie.mkv", "movie.nfo"]
    assert all(op.undone_at is not None for op in operations)
    service._restore_rows.assert_awaited_once()

    with pytest.raises(UndoError) as again:
        asyncio.run(service.undo(batch_id="b1"))
    assert again.value.code == "NOTHING_TO_UNDO"


@pytest.mark.parametrize("tamper", ["removed", "resized", "source_reused"])
def test_undoing_a_rename_touches_nothing_when_the_files_changed(tmp_path, tamper):
    folder, operations = _renamed(tmp_path)
    if tamper == "removed":
        (folder / "Movie (1999).nfo").unlink()
    elif tamper == "resized":
        (folder / "Movie (1999).mkv").write_bytes(b"a different file")
    else:
        (folder / "movie.mkv").write_bytes(b"someone else")
    before = sorted(os.listdir(folder))

    with pytest.raises(UndoError) as refused:
        asyncio.run(_undo_service(operations).undo(batch_id="b1"))

    assert refused.value.code == "UNDO_CONFLICT" and refused.value.problems
    assert sorted(os.listdir(folder)) == before
    assert all(op.undone_at is None for op in operations)


def test_undo_of_an_unknown_move_is_not_found():
    with pytest.raises(UndoError) as missing:
        asyncio.run(_undo_service([]).undo(operation_id="nope"))
    assert missing.value.code == "OPERATION_NOT_FOUND"


def test_a_recorder_outside_the_inbox_stamps_its_batch_and_origin():
    started = {}

    class _Log:
        async def start(self, **fields):
            started.update(fields)
            return "op-1"

    recorder = OperationRecorder(_Log(), None, None, batch_id="b1", origin=ORIGIN_RENAME)
    asyncio.run(recorder.before(OP_MOVE, src="/a", dst="/b"))
    assert (started["batch_id"], started["origin"]) == ("b1", ORIGIN_RENAME)

    # An Inbox plan sends neither, so a log that predates the columns keeps working.
    started.clear()
    asyncio.run(OperationRecorder(_Log(), "q1", "a1").before(OP_MOVE, src="/a", dst="/b"))
    assert "batch_id" not in started and "origin" not in started


# ---------------------------------------------------------------------------
# putting an ignored file back
# ---------------------------------------------------------------------------

def _queued(tmp_path, status):
    media_file = tmp_path / "movie.mkv"
    media_file.write_bytes(b"x")
    service = IngressQueueService()
    item = service.add_manual_file(os.fspath(media_file))
    item.status = status
    item.processed_at = 123.0
    return service, item, media_file


@pytest.mark.parametrize("status", [QUEUE_IGNORED, QUEUE_DISMISSED])
def test_an_ignored_or_dismissed_file_goes_back_to_the_inbox(tmp_path, status):
    service, item, _ = _queued(tmp_path, status)

    restored = asyncio.run(service.restore_item(item.id))

    assert restored.status == QUEUE_PENDING
    assert restored.processed_at is None and restored.last_error is None


def test_only_a_closed_file_can_be_put_back(tmp_path):
    service, item, _ = _queued(tmp_path, QUEUE_NEEDS_REVIEW)
    with pytest.raises(ValueError):
        asyncio.run(service.restore_item(item.id))
    assert item.status == QUEUE_NEEDS_REVIEW


def test_a_file_that_is_gone_cannot_be_put_back(tmp_path):
    service, item, media_file = _queued(tmp_path, QUEUE_IGNORED)
    media_file.unlink()
    with pytest.raises(FileNotFoundError):
        asyncio.run(service.restore_item(item.id))
    assert item.status == QUEUE_IGNORED


def test_putting_back_an_unknown_item_returns_none():
    assert asyncio.run(IngressQueueService().restore_item("nope")) is None


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

@pytest.fixture()
def app():
    from main import app as fastapi_app
    return fastapi_app


def _wire(app, queue_service=None):
    app.state.ingress_queue_service = queue_service or SimpleNamespace(
        db_session_factory=MagicMock(), lock=threading.RLock(), items_by_id={},
    )
    app.state.file_manager = MagicMock()


async def _undo(app, entry_id):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return await client.post("/api/activity/undo", json={"id": entry_id})


@pytest.mark.asyncio
async def test_undo_route_rejects_an_id_it_does_not_know(app):
    _wire(app)
    response = await _undo(app, "nonsense")
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "BAD_ENTRY"


@pytest.mark.asyncio
async def test_undo_route_sends_each_kind_of_entry_to_its_undo(app, monkeypatch):
    import api.activity as routes

    _wire(app)
    filed = AsyncMock(return_value={"success": True, "filesRestored": 1, "errors": []})
    moved = AsyncMock(return_value={"success": True, "filesRestored": 2, "errors": []})
    monkeypatch.setattr(routes.IngestUndoService, "undo_queue_item", filed)
    monkeypatch.setattr(routes.MoveUndoService, "undo", moved)

    assert (await _undo(app, "item:q1")).json()["data"]["message"] == "Moved 1 file back."
    filed.assert_awaited_once_with("q1")
    assert (await _undo(app, "batch:b1")).json()["data"]["message"] == "Moved 2 files back."
    moved.assert_awaited_with(batch_id="b1", operation_id=None)
    await _undo(app, "op:o1")
    moved.assert_awaited_with(batch_id=None, operation_id="o1")


@pytest.mark.asyncio
async def test_undo_route_reports_a_conflict_with_its_reasons(app, monkeypatch):
    import api.activity as routes

    _wire(app)
    refused = AsyncMock(side_effect=UndoError("UNDO_CONFLICT", "no longer matches", ["The file is no longer at x"]))
    monkeypatch.setattr(routes.MoveUndoService, "undo", refused)

    response = await _undo(app, "batch:b1")

    assert response.status_code == 409
    assert response.json()["detail"]["problems"] == ["The file is no longer at x"]


@pytest.mark.asyncio
async def test_undo_route_puts_an_ignored_file_back(app, tmp_path):
    service, item, media_file = _queued(tmp_path, QUEUE_IGNORED)
    _wire(app, service)

    response = await _undo(app, f"queue:{item.id}")
    assert response.status_code == 200
    assert response.json()["data"]["item"]["status"] == QUEUE_PENDING

    # Already back: there is nothing left to undo.
    assert (await _undo(app, f"queue:{item.id}")).status_code == 400

    item.status = QUEUE_IGNORED
    media_file.unlink()
    gone = await _undo(app, f"queue:{item.id}")
    assert gone.status_code == 409 and gone.json()["detail"]["code"] == "FILE_GONE"
    assert (await _undo(app, "queue:nope")).status_code == 404


@pytest.mark.asyncio
async def test_list_route_rejects_an_unknown_filter(app):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/activity?kind=everything")
    assert response.status_code == 400


# ---------------------------------------------------------------------------
# listing and sweep (Postgres)
# ---------------------------------------------------------------------------

async def _database():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from db.models import Base

    engine = create_async_engine(TEST_DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _row(item_id, path, ingest, status, processed_minutes=0, **fields):
    from db.models import IngressQueueItem as DBQueueItem

    return DBQueueItem(
        id=item_id, file_path=os.fspath(path), file_name=os.path.basename(os.fspath(path)),
        ingress_path=os.fspath(ingest), file_size=1, detected_at=T0, queued_at=T0, status=status,
        processed_at=T0 + timedelta(minutes=processed_minutes), priority=5, attempts=0,
        parsed_info={}, best_match={}, match_candidates=[], **fields,
    )


@integration
@pytest.mark.integration
async def test_listing_merges_moves_and_closed_rows_newest_first(tmp_path):
    from db.models import IngestOperation

    ingest = tmp_path / "ingest"
    ingest.mkdir()
    engine, sessions = await _database()
    try:
        async with sessions() as session:
            session.add_all([
                IngestOperation(id="m1", queue_item_id="q1", op=OP_MOVE, src="/in/a.mkv", dst="/lib/a.mkv",
                                status=STATUS_DONE, executed_at=T0, created_at=T0),
                IngestOperation(id="nfo", queue_item_id="q1", op="write_nfo", dst="/lib/a.nfo",
                                status=STATUS_DONE, executed_at=T0, created_at=T0),
                IngestOperation(id="r1", batch_id="b1", origin=ORIGIN_RENAME, op=OP_MOVE, src="/lib/b.mkv",
                                dst="/lib/B.mkv", status=STATUS_DONE,
                                executed_at=T0 + timedelta(minutes=10), created_at=T0 + timedelta(minutes=10)),
                _row("ig", ingest / "ig.mkv", ingest, QUEUE_IGNORED, 20),
                _row("di", ingest / "di.mkv", ingest, QUEUE_DISMISSED, 30),
                _row("open", ingest / "open.mkv", ingest, QUEUE_NEEDS_REVIEW, 40),
                _row("gone", ingest / "gone.mkv", ingest, QUEUE_IGNORED, 50,
                     file_missing_since=T0),
                _row("cleared", ingest / "cleared.mkv", ingest, QUEUE_IGNORED, 60,
                     last_error=activity_service.GONE_NOTE),
            ])
            await session.commit()

        async with sessions() as session:
            listing = await activity_service.list_entries(session)
            assert [entry["id"] for entry in listing["items"]] == ["queue:di", "queue:ig", "batch:b1", "item:q1"]
            assert listing["counts"] == {"all": 4, "filed": 1, "renamed": 1, "ignored": 2}
            page = await activity_service.list_entries(session, kind="ignored", limit=1, offset=1)
            assert [entry["id"] for entry in page["items"]] == ["queue:ig"] and page["total"] == 2
    finally:
        await engine.dispose()


@integration
@pytest.mark.integration
async def test_recorded_rename_is_undone_and_its_library_row_follows(tmp_path):
    from db.models import MediaFile

    folder = tmp_path / "Movie (1999)"
    folder.mkdir()
    renamed = folder / "Movie (1999).mkv"
    renamed.write_bytes(b"video")
    original = folder / "movie.mkv"
    engine, sessions = await _database()
    try:
        recorder = OperationRecorder(OperationLog(sessions), None, None, batch_id="b1", origin=ORIGIN_RENAME)
        op_id = await recorder.before(OP_MOVE, src=os.fspath(original), dst=os.fspath(renamed), size_before=5)
        await recorder.done(op_id, dst=os.fspath(renamed), size=5)
        async with sessions() as session:
            session.add(MediaFile(id="f1", file_path=os.fspath(renamed), file_name=renamed.name, file_size=5))
            await session.commit()

        result = await MoveUndoService(sessions, _Files()).undo(batch_id="b1")

        assert result["success"] and original.is_file() and not renamed.exists()
        async with sessions() as session:
            row = await session.get(MediaFile, "f1")
            assert os.path.normpath(row.file_path) == os.path.normpath(os.fspath(original))
            listing = await activity_service.list_entries(session)
            assert listing["items"][0]["state"] == "undone" and not listing["items"][0]["canUndo"]
    finally:
        await engine.dispose()


@integration
@pytest.mark.integration
async def test_the_sweep_stamps_gone_ignored_rows_without_reporting_them(tmp_path):
    from sqlalchemy import select

    from db.models import IngressQueueItem as DBQueueItem

    ingest = tmp_path / "ingest"
    ingest.mkdir()
    (ingest / "kept.mkv").write_bytes(b"x")
    engine, sessions = await _database()
    try:
        async with sessions() as session:
            session.add_all([
                _row("kept", ingest / "kept.mkv", ingest, QUEUE_IGNORED),
                _row("ghost", ingest / "ghost.mkv", ingest, QUEUE_IGNORED),
            ])
            await session.commit()
        service = IngressQueueService(db_session_factory=sessions)

        summary = await service.sweep_missing_files()

        assert summary == {"checked": 0, "marked": 0, "restored": 0, "missing": 0}
        assert (await service.list_missing_items())["total"] == 0
        async with sessions() as session:
            rows = (await session.execute(select(DBQueueItem))).scalars().all()
            assert {row.id: row.file_missing_since is not None for row in rows} == {"kept": False, "ghost": True}
            listing = await activity_service.list_entries(session)
            assert [entry["id"] for entry in listing["items"]] == ["queue:kept"]
    finally:
        await engine.dispose()
