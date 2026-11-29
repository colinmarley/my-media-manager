"""
Inbox rows whose file left the ingest folder, and the ``dismissed`` status.

The sweep, the listing and the clear run real SQL (column selects and bulk
updates), so those tests need Postgres: set INGRESS_TRIAGE_TEST_DATABASE_URL
(for example a throwaway ``postgres:16`` container). The rest run anywhere.
"""

import asyncio
import os
from datetime import datetime, timezone

import pytest

from services.ingress_queue_service import (
    IngressQueueService,
    QUEUE_ALL_STATUSES,
    QUEUE_DISMISSED,
    QUEUE_FAILED,
    QUEUE_IGNORED,
    QUEUE_NEEDS_REVIEW,
    QUEUE_PENDING,
    QUEUE_TERMINAL_STATUSES,
)
from services.ingress_triage_service import (
    BULK_ACCEPT,
    BULK_ACTION_STATUSES,
    BULK_RETRY,
    IngressTriageService,
)

TEST_DB_URL = os.environ.get("INGRESS_TRIAGE_TEST_DATABASE_URL")
integration = pytest.mark.skipif(not TEST_DB_URL, reason="INGRESS_TRIAGE_TEST_DATABASE_URL not set")
QUEUED_AT = datetime(2024, 5, 1, 12, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# dismissed
# ---------------------------------------------------------------------------

def test_dismissed_is_a_status_of_its_own():
    assert QUEUE_DISMISSED == "dismissed"
    assert QUEUE_DISMISSED in QUEUE_ALL_STATUSES
    # Not final: a dismissed file can be brought back.
    assert QUEUE_DISMISSED not in QUEUE_TERMINAL_STATUSES
    assert QUEUE_DISMISSED in BULK_ACTION_STATUSES[BULK_RETRY]
    assert QUEUE_DISMISSED in BULK_ACTION_STATUSES[BULK_ACCEPT]


def test_dismiss_sets_the_item_aside_without_an_error(tmp_path):
    media_file = tmp_path / "movie.mkv"
    media_file.write_bytes(b"x")
    service = IngressQueueService()
    item = service.add_manual_file(os.fspath(media_file))
    item.status = QUEUE_NEEDS_REVIEW
    item.last_error = "old error"

    dismissed = asyncio.run(service.dismiss_item(item.id))

    assert dismissed.status == QUEUE_DISMISSED
    assert dismissed.last_error is None
    assert service.get_queue_status()["counts"][QUEUE_DISMISSED] == 1
    assert service.get_queue_status()["counts"][QUEUE_FAILED] == 0


def test_dismiss_of_an_unknown_item_returns_none():
    assert asyncio.run(IngressQueueService().dismiss_item("nope")) is None


def test_a_dismissed_item_can_be_retried(tmp_path):
    media_file = tmp_path / "movie.mkv"
    media_file.write_bytes(b"x")
    service = IngressQueueService()
    item = service.add_manual_file(os.fspath(media_file))
    asyncio.run(service.dismiss_item(item.id))

    retried = asyncio.run(service.retry_item(item.id))

    assert retried.status == QUEUE_PENDING


# ---------------------------------------------------------------------------
# missing files (Postgres)
# ---------------------------------------------------------------------------

async def _database():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from db.models import Base

    engine = create_async_engine(TEST_DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _row(item_id, path, ingest, status=QUEUE_NEEDS_REVIEW):
    from db.models import IngressQueueItem as DBQueueItem

    return DBQueueItem(
        id=item_id,
        file_path=os.fspath(path),
        file_name=os.path.basename(os.fspath(path)),
        ingress_path=os.fspath(ingest),
        file_size=1024,
        detected_at=QUEUED_AT,
        queued_at=QUEUED_AT,
        status=status,
        priority=5,
        attempts=0,
        parsed_info={"title": item_id},
        best_match={"media_type": "movie", "title": item_id},
        match_candidates=[],
    )


async def _statuses(sessions):
    from sqlalchemy import select

    from db.models import IngressQueueItem as DBQueueItem

    async with sessions() as session:
        rows = (await session.execute(select(DBQueueItem))).scalars().all()
    return {row.id: (row.status, row.file_missing_since is not None) for row in rows}


@integration
@pytest.mark.integration
async def test_sweep_marks_gone_files_and_unmarks_returned_ones(tmp_path):
    ingest = tmp_path / "ingest"
    ingest.mkdir()
    here = ingest / "here.mkv"
    here.write_bytes(b"x")
    gone = ingest / "gone.mkv"
    engine, sessions = await _database()
    try:
        async with sessions() as session:
            session.add_all([
                _row("here", here, ingest),
                _row("gone", gone, ingest),
                _row("gone-dismissed", ingest / "gone2.mkv", ingest, status=QUEUE_DISMISSED),
                _row("gone-ignored", ingest / "gone3.mkv", ingest, status=QUEUE_IGNORED),
            ])
            await session.commit()
        service = IngressQueueService(db_session_factory=sessions)

        summary = await service.sweep_missing_files()

        assert (summary["checked"], summary["marked"], summary["restored"], summary["missing"]) == (3, 2, 0, 2)
        assert await _statuses(sessions) == {
            "here": (QUEUE_NEEDS_REVIEW, False),
            "gone": (QUEUE_NEEDS_REVIEW, True),
            "gone-dismissed": (QUEUE_DISMISSED, True),
            "gone-ignored": (QUEUE_IGNORED, True),  # stamped, but not counted or reported
        }

        # A second run changes nothing; the file coming back clears the mark.
        assert (await service.sweep_missing_files())["marked"] == 0
        gone.write_bytes(b"x")
        again = await service.sweep_missing_files()
        assert (again["restored"], again["missing"]) == (1, 1)
        assert (await _statuses(sessions))["gone"] == (QUEUE_NEEDS_REVIEW, False)
    finally:
        await engine.dispose()


@integration
@pytest.mark.integration
async def test_sweep_marks_nothing_when_the_ingest_root_is_unavailable(tmp_path):
    missing_root = tmp_path / "not-mounted"
    empty_root = tmp_path / "empty"
    empty_root.mkdir()
    engine, sessions = await _database()
    try:
        async with sessions() as session:
            session.add_all([
                _row("a", missing_root / "a.mkv", missing_root),
                _row("b", empty_root / "b.mkv", empty_root),
            ])
            await session.commit()
        service = IngressQueueService(db_session_factory=sessions)

        summary = await service.sweep_missing_files()

        assert summary["marked"] == 0
        assert {flag for _status, flag in (await _statuses(sessions)).values()} == {False}
    finally:
        await engine.dispose()


@integration
@pytest.mark.integration
async def test_sweep_drops_a_gone_file_from_the_in_memory_queue(tmp_path):
    ingest = tmp_path / "ingest"
    ingest.mkdir()
    (ingest / "keep.mkv").write_bytes(b"x")
    doomed = ingest / "doomed.mkv"
    doomed.write_bytes(b"x")
    engine, sessions = await _database()
    try:
        service = IngressQueueService(db_session_factory=sessions)
        item = service.add_manual_file(os.fspath(doomed), ingress_path=os.fspath(ingest))
        item.status = QUEUE_NEEDS_REVIEW
        await service._persist_queue_item(item)
        doomed.unlink()

        await service.sweep_missing_files()

        assert service.get_queue_items() == []
        assert os.fspath(doomed) not in service.path_to_item_id
        listing = await service.list_missing_items()
        assert listing["total"] == 1
        assert listing["items"][0]["file_name"] == "doomed.mkv"
        assert listing["items"][0]["missing_since"]
    finally:
        await engine.dispose()


@integration
@pytest.mark.integration
async def test_clear_closes_gone_rows_and_keeps_a_file_that_came_back(tmp_path):
    ingest = tmp_path / "ingest"
    ingest.mkdir()
    (ingest / "here.mkv").write_bytes(b"x")
    returned = ingest / "returned.mkv"
    engine, sessions = await _database()
    try:
        async with sessions() as session:
            session.add_all([
                _row("here", ingest / "here.mkv", ingest),
                _row("gone", ingest / "gone.mkv", ingest),
                _row("returned", returned, ingest),
            ])
            await session.commit()
        service = IngressQueueService(db_session_factory=sessions)
        await service.sweep_missing_files()
        returned.write_bytes(b"x")  # came back after the sweep, before the click

        result = await service.clear_missing_items()

        assert result == {"cleared": 1}
        statuses = await _statuses(sessions)
        assert statuses["gone"][0] == QUEUE_IGNORED
        assert statuses["here"] == (QUEUE_NEEDS_REVIEW, False)
        assert statuses["returned"] == (QUEUE_NEEDS_REVIEW, False)
        assert (await service.list_missing_items())["total"] == 0
    finally:
        await engine.dispose()


def _watcher_file(path, ingest):
    from services.file_watcher_service import QueuedIngressFile

    return QueuedIngressFile(
        file_path=os.fspath(path), file_name=path.name, ingress_path=os.fspath(ingest),
        detected_at=1.0, queued_at=2.0, file_size=1, last_event_type="created",
    )


@integration
@pytest.mark.integration
async def test_a_file_that_returns_after_being_cleared_is_queued_again(tmp_path):
    ingest = tmp_path / "ingest"
    ingest.mkdir()
    (ingest / "here.mkv").write_bytes(b"x")
    wanderer = ingest / "wanderer.mkv"
    ignored = ingest / "ignored.mkv"
    ignored.write_bytes(b"x")
    engine, sessions = await _database()
    try:
        async with sessions() as session:
            session.add_all([
                _row("wanderer", wanderer, ingest),
                _row("ignored", ignored, ingest, status=QUEUE_IGNORED),
            ])
            await session.commit()
        service = IngressQueueService(db_session_factory=sessions)
        await service.load_persisted_paths()
        assert await service.clear_missing_items() == {"cleared": 1}
        wanderer.write_bytes(b"x")

        # Same process: the cleared path is queued again under its row's id.
        again = service.add_from_watcher(_watcher_file(wanderer, ingest))
        assert again is not None and again.id == "wanderer" and again.status == QUEUE_PENDING
        # A file a person chose to ignore stays ignored.
        assert service.add_from_watcher(_watcher_file(ignored, ingest)) is None

        # After a restart the index is rebuilt from the table and says the same.
        restarted = IngressQueueService(db_session_factory=sessions)
        await restarted.load_persisted_paths()
        after_restart = restarted.add_from_watcher(_watcher_file(wanderer, ingest))
        assert after_restart is not None and after_restart.id == "wanderer"
        assert restarted.add_from_watcher(_watcher_file(ignored, ingest)) is None

        # The same holds when a list view has loaded the closed rows back into memory.
        async with sessions() as session:
            session.add(_row("wanderer-2", ingest / "wanderer2.mkv", ingest))
            await session.commit()
        viewed = IngressQueueService(db_session_factory=sessions)
        await viewed.load_persisted_paths()
        await viewed.clear_missing_items()
        (ingest / "wanderer2.mkv").write_bytes(b"x")
        assert await viewed.hydrate_item("wanderer-2") is not None
        assert await viewed.hydrate_item("ignored") is not None
        back = viewed.add_from_watcher(_watcher_file(ingest / "wanderer2.mkv", ingest))
        assert back is not None and back.status == QUEUE_PENDING and back.last_error is None
        assert viewed.add_from_watcher(_watcher_file(ignored, ingest)).status == QUEUE_IGNORED
    finally:
        await engine.dispose()


@integration
@pytest.mark.integration
async def test_gone_rows_are_left_out_of_the_grouped_listing(tmp_path):
    ingest = tmp_path / "ingest"
    ingest.mkdir()
    (ingest / "here.mkv").write_bytes(b"x")
    engine, sessions = await _database()
    try:
        async with sessions() as session:
            session.add_all([
                _row("here", ingest / "here.mkv", ingest),
                _row("gone", ingest / "gone.mkv", ingest),
            ])
            await session.commit()
        service = IngressQueueService(db_session_factory=sessions)
        triage = IngressTriageService(service, db_session_factory=sessions)

        before = await triage.get_queue_groups(statuses=[QUEUE_NEEDS_REVIEW])
        await service.sweep_missing_files()
        after = await triage.get_queue_groups(statuses=[QUEUE_NEEDS_REVIEW])

        assert before["total_items"] == 2
        assert after["total_items"] == 1
    finally:
        await engine.dispose()
