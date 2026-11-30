"""A failed queue-row write after a file was moved is retried, recorded and repaired (D6).

The Postgres tests run when INGRESS_TRIAGE_TEST_DATABASE_URL is set (a throwaway ``postgres:16``).
"""

import asyncio
import os
import shutil
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from services.ingest_operations import OP_MOVE, OperationLog, OperationRecorder
from services.ingress_queue_service import (
    QUEUE_COMPLETED,
    QUEUE_NEEDS_REVIEW,
    QUEUE_PENDING,
    IngressQueueService,
)

TEST_DB_URL = os.environ.get("INGRESS_TRIAGE_TEST_DATABASE_URL")
integration = pytest.mark.skipif(not TEST_DB_URL, reason="INGRESS_TRIAGE_TEST_DATABASE_URL not set")
T0 = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)
BEST = {"source": "manual", "title": "Some Movie", "year": 2010, "media_type": "movie",
        "confidence_score": 95, "media_id": "123", "imdb_id": "tt0000123"}


class _StubMatcher:
    def search_and_match(self, parsed_info):
        return {"status": "success", "found": True, "candidates": [BEST], "best_match": dict(BEST),
                "ambiguous": False, "margin": None}


class _MovingOrchestrator:
    """Files the item the way the organizer does: an ingest_operations row around a real move."""

    def __init__(self, sessions, library):
        self.sessions, self.library = sessions, library

    async def auto_assign(self, queue_item, force_organize=False):
        src = queue_item["file_path"]
        dst = os.path.join(self.library, "Movies", "Some Movie (2010)", os.path.basename(src))
        recorder = OperationRecorder(OperationLog(self.sessions), queue_item["id"], "a-1")
        op_id = await recorder.before(OP_MOVE, src=src, planned_dst=dst, size_before=os.path.getsize(src))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.move(src, dst)
        await recorder.done(op_id, dst=dst)
        return {"assignment_id": "a-1", "organized": True,
                "organization_result": {"success": True,
                                        "operations": [{"source": src, "destination": dst, "success": True}]}}


async def _database():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from db.models import Base

    engine = create_async_engine(TEST_DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _source_file(tmp_path):
    path = tmp_path / "ingest" / "Some Movie (2010)" / "Some Movie (2010).mkv"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * 64)
    return os.fspath(path)


def _service(sessions, orchestrator=None):
    service = IngressQueueService(auto_matcher_service=_StubMatcher(), assignment_orchestrator=orchestrator,
                                  auto_assign_threshold=80, db_session_factory=sessions)
    service.PERSIST_RETRY_DELAYS_SECONDS = (0, 0)
    return service


async def _row(sessions, item_id):
    from db.models import IngressQueueItem as DBQueueItem

    async with sessions() as session:
        return await session.get(DBQueueItem, item_id)


async def _ops(sessions, item_id):
    from db.models import IngestOperation

    async with sessions() as session:
        return list((await session.execute(
            select(IngestOperation).where(IngestOperation.queue_item_id == item_id)
            .order_by(IngestOperation.created_at)
        )).scalars().all())


def _fail_writes(service, when, times=None):
    """Make the row write raise while ``when(item)`` holds (``times`` times, or always)."""
    real = service._write_queue_item_once
    calls = {"failed": 0}

    async def flaky(item):
        if when(item) and (times is None or calls["failed"] < times):
            calls["failed"] += 1
            raise OSError("database went away")
        return await real(item)

    service._write_queue_item_once = flaky
    return calls


# ---------------------------------------------------------------------------
# no database needed
# ---------------------------------------------------------------------------


class _DownFactory:
    def __call__(self):
        raise OSError("database is down")


@pytest.mark.asyncio
async def test_a_write_that_keeps_failing_is_retried_then_kept_for_later(tmp_path, monkeypatch):
    import services.ingress_queue_service as module

    errors = []
    monkeypatch.setattr(module.logger, "error", lambda message, **kw: errors.append((message, kw)))
    service = _service(_DownFactory())
    item = service.add_manual_file(_source_file(tmp_path))
    attempts = {"n": 0}

    async def failing(target):
        attempts["n"] += 1
        raise OSError("database is down")

    service._write_queue_item_once = failing
    item.status = QUEUE_COMPLETED

    assert await service._persist_queue_item(item) is False
    assert attempts["n"] == service.PERSIST_ATTEMPTS
    assert service.get_queue_status()["unsaved"] == 1
    assert errors and errors[0][1]["item_id"] == item.id  # not swallowed: logged as an error


# ---------------------------------------------------------------------------
# Postgres
# ---------------------------------------------------------------------------


@integration
@pytest.mark.integration
async def test_a_write_that_fails_twice_is_saved_on_the_third_try(tmp_path):
    engine, sessions = await _database()
    try:
        service = _service(sessions)
        item = service.add_manual_file(_source_file(tmp_path))
        await service._persist_queue_item(item)
        calls = _fail_writes(service, lambda target: target.status == QUEUE_NEEDS_REVIEW, times=2)
        item.status = QUEUE_NEEDS_REVIEW

        assert await service._persist_queue_item(item) is True
        assert calls["failed"] == 2
        assert (await _row(sessions, item.id)).status == QUEUE_NEEDS_REVIEW
        assert service.get_queue_status()["unsaved"] == 0
    finally:
        await engine.dispose()


@integration
@pytest.mark.integration
async def test_a_failed_write_after_the_move_is_recorded_and_repaired_on_restart(tmp_path):
    library = os.fspath(tmp_path / "library")
    engine, sessions = await _database()
    try:
        service = _service(sessions, _MovingOrchestrator(sessions, library))
        item = service.add_manual_file(_source_file(tmp_path))
        source = item.file_path
        await service._persist_queue_item(item)
        _fail_writes(service, lambda target: target.status == QUEUE_COMPLETED)

        processed = await service.process_next_item()

        assert processed.status == QUEUE_COMPLETED and not os.path.exists(source)
        assert (await _row(sessions, item.id)).status == QUEUE_PENDING  # the database did not get it
        ops = await _ops(sessions, item.id)
        assert [op.op for op in ops] == [OP_MOVE, IngressQueueService.OP_QUEUE_ROW_UNSAVED]
        marker = ops[-1]
        assert marker.status == "failed" and marker.src == source and "database went away" in marker.error
        assert service.get_queue_status()["unsaved"] == 1

        # The process restarts before the database comes back: the log repairs the row.
        restarted = _service(sessions)
        summary = await restarted.reconcile_filed_rows()
        assert summary["repaired"] == 1
        row = await _row(sessions, item.id)
        assert row.status == QUEUE_COMPLETED and row.proposed_path == ops[0].dst
        assert os.path.isfile(row.proposed_path)
        assert (await restarted.reconcile_filed_rows())["found"] == 0  # nothing left to repair
    finally:
        await engine.dispose()


@integration
@pytest.mark.integration
async def test_flush_saves_what_failed_once_the_database_is_back(tmp_path):
    engine, sessions = await _database()
    try:
        service = _service(sessions)
        item = service.add_manual_file(_source_file(tmp_path))
        await service._persist_queue_item(item)
        calls = _fail_writes(service, lambda target: target.status == QUEUE_NEEDS_REVIEW,
                             times=service.PERSIST_ATTEMPTS)
        item.status = QUEUE_NEEDS_REVIEW
        assert await service._persist_queue_item(item) is False
        assert calls["failed"] == service.PERSIST_ATTEMPTS

        assert await service.flush_unsaved_items() == 1
        assert (await _row(sessions, item.id)).status == QUEUE_NEEDS_REVIEW
        assert service.get_queue_status()["unsaved"] == 0
    finally:
        await engine.dispose()


@integration
@pytest.mark.integration
@pytest.mark.parametrize("case", ["file_back_at_source", "move_undone", "destination_missing"])
async def test_reconcile_leaves_rows_alone_unless_the_file_is_where_the_log_says(tmp_path, case):
    from db.models import IngestOperation
    from db.models import IngressQueueItem as DBQueueItem

    src = tmp_path / "ingest" / "a.mkv"
    dst = tmp_path / "library" / "Movies" / "A (2001)" / "a.mkv"
    src.parent.mkdir(parents=True)
    dst.parent.mkdir(parents=True)
    if case == "file_back_at_source":
        src.write_bytes(b"x")
        dst.write_bytes(b"x")
    elif case == "move_undone":
        dst.write_bytes(b"x")
    engine, sessions = await _database()
    try:
        async with sessions() as session:
            session.add_all([
                DBQueueItem(id="q1", file_path=os.fspath(src), file_name="a.mkv", ingress_path=os.fspath(src.parent),
                            file_size=1, queued_at=T0, status=QUEUE_NEEDS_REVIEW, priority=5, attempts=1,
                            parsed_info={}, best_match={}, match_candidates=[]),
                IngestOperation(id="m1", queue_item_id="q1", op=OP_MOVE, src=os.fspath(src), dst=os.fspath(dst),
                                status="done", executed_at=T0, created_at=T0,
                                undone_at=T0 if case == "move_undone" else None),
            ])
            await session.commit()

        summary = await _service(sessions).reconcile_filed_rows()

        assert summary["repaired"] == 0
        assert (await _row(sessions, "q1")).status == QUEUE_NEEDS_REVIEW
    finally:
        await engine.dispose()


def test_startup_reconciles_before_the_processor_runs():
    import inspect

    import main

    source = inspect.getsource(main.lifespan)
    assert "reconcile_filed_rows()" in source
    assert source.index("reconcile_filed_rows()") < source.index("run_ingress_auto_processor(app)")
    assert "flush_unsaved_items()" in inspect.getsource(main.run_ingress_auto_processor)
