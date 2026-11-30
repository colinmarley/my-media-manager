"""Retention of closed Inbox rows, the undo guard and the status index (D10).

Runs against a throwaway ``postgres:16`` when INGRESS_TRIAGE_TEST_DATABASE_URL is set;
the migration checks run anywhere.
"""

import importlib.util
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from services import retention_service
from services.retention_service import GONE_NOTE, run_retention

TEST_DB_URL = os.environ.get("INGRESS_TRIAGE_TEST_DATABASE_URL")
integration = pytest.mark.skipif(not TEST_DB_URL, reason="INGRESS_TRIAGE_TEST_DATABASE_URL not set")
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
VERSIONS = Path(__file__).resolve().parents[1] / "alembic" / "versions"
MIGRATION = VERSIONS / "e59b1c2d3f4a_ingress_queue_status_index.py"


def _days_ago(days):
    return NOW - timedelta(days=days)


def _row(item_id, status, closed_days_ago, missing=False, **fields):
    from db.models import IngressQueueItem as DBQueueItem

    return DBQueueItem(
        id=item_id, file_path=f"/ingest/{item_id}.mkv", file_name=f"{item_id}.mkv", ingress_path="/ingest",
        file_size=1, queued_at=_days_ago(closed_days_ago + 1), status=status, priority=5, attempts=1,
        processed_at=_days_ago(closed_days_ago), file_missing_since=_days_ago(closed_days_ago) if missing else None,
        parsed_info={}, best_match={}, match_candidates=[], **fields,
    )


def _move(op_id, item_id, undone=False):
    from db.models import IngestOperation

    return IngestOperation(id=op_id, queue_item_id=item_id, op="move", src=f"/ingest/{item_id}.mkv",
                           dst=f"/library/{item_id}.mkv", status="done", executed_at=NOW, created_at=NOW,
                           undone_at=NOW if undone else None)


async def _database(rows):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from db.models import Base

    engine = create_async_engine(TEST_DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as session:
        session.add_all(rows)
        await session.commit()
    return engine, sessions


async def _left(sessions):
    from db.models import IngressQueueItem as DBQueueItem

    async with sessions() as session:
        return set((await session.execute(select(DBQueueItem.id))).scalars().all())


def _fixture_rows():
    return [
        # decisions still to make: never deleted, however old
        _row("review-old", "needs_review", 2000, missing=True),
        _row("failed-old", "failed", 2000, missing=True),
        _row("pending-old", "pending", 2000, missing=True),
        # a person's ignore
        _row("ignored-gone-old", "ignored", 400, missing=True),
        _row("ignored-gone-new", "ignored", 30, missing=True),
        _row("ignored-present-old", "ignored", 2000),  # file still in ingest: keeps it ignored
        # dismissed
        _row("dismissed-gone-old", "dismissed", 400, missing=True),
        _row("dismissed-present-old", "dismissed", 2000),
        # closed because the file left the ingest folder (Clear missing)
        _row("gone-old", "ignored", 200, last_error=GONE_NOTE),
        _row("gone-new", "ignored", 10, last_error=GONE_NOTE),
        # completed: an undoable filing keeps its row, an undone or move-less one goes
        _row("completed-undoable", "completed", 400),
        _row("completed-undone", "completed", 400),
        _row("completed-no-moves", "completed", 400),
        _row("completed-new", "completed", 10),
        _move("m1", "completed-undoable"),
        _move("m2", "completed-undone", undone=True),
        # an ignored row whose earlier filing is still undoable
        _row("ignored-gone-undoable", "ignored", 400, missing=True),
        _move("m3", "ignored-gone-undoable"),
    ]


ALL_IDS = {
    "review-old", "failed-old", "pending-old", "ignored-gone-old", "ignored-gone-new", "ignored-present-old",
    "dismissed-gone-old", "dismissed-present-old", "gone-old", "gone-new", "completed-undoable",
    "completed-undone", "completed-no-moves", "completed-new", "ignored-gone-undoable",
}


@integration
@pytest.mark.integration
async def test_defaults_delete_no_closed_rows_and_only_count_them():
    engine, sessions = await _database(_fixture_rows())
    try:
        counts = await run_retention(sessions, now=NOW, dry_run=False, closed_queue_enabled=False,
                                     ignored_queue_days=365, dismissed_queue_days=365, gone_queue_days=180,
                                     completed_queue_days=90, history_days=180)
        left = await _left(sessions)
    finally:
        await engine.dispose()

    # Only the completed target deletes while the gate is off.
    assert ALL_IDS - left == {"completed-undone", "completed-no-moves"}
    assert counts["ingress_queue_ignored"] == 1  # ignored-gone-old, counted not deleted
    assert counts["ingress_queue_dismissed"] == 1
    assert counts["ingress_queue_gone"] == 1


@integration
@pytest.mark.integration
async def test_enabled_deletes_only_old_closed_rows_whose_file_is_gone():
    engine, sessions = await _database(_fixture_rows())
    try:
        counts = await run_retention(sessions, now=NOW, dry_run=False, closed_queue_enabled=True,
                                     ignored_queue_days=365, dismissed_queue_days=365, gone_queue_days=180,
                                     completed_queue_days=90, history_days=180)
        left = await _left(sessions)
    finally:
        await engine.dispose()

    assert ALL_IDS - left == {
        "completed-undone", "completed-no-moves", "ignored-gone-old", "dismissed-gone-old", "gone-old",
    }
    assert {"review-old", "failed-old", "pending-old"} <= left
    assert {"ignored-present-old", "dismissed-present-old"} <= left
    assert {"completed-undoable", "ignored-gone-undoable"} <= left  # undo still needs them
    assert counts["ingress_queue_completed"] == 2
    assert counts["ingress_queue_ignored"] == 1 and counts["ingress_queue_gone"] == 1


@integration
@pytest.mark.integration
async def test_preview_counts_with_shorter_windows_and_deletes_nothing(monkeypatch):
    from api.mobile_auth import require_any_auth
    from main import app

    engine, sessions = await _database(_fixture_rows())
    monkeypatch.setattr("db.database.AsyncSessionLocal", sessions)

    async def _signed_in():
        return object()

    app.dependency_overrides[require_any_auth] = _signed_in
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get("/api/ingress/retention/preview",
                                    params={"ignoredDays": 7, "goneDays": 7, "dismissedDays": 0})
        left = await _left(sessions)
    finally:
        app.dependency_overrides.pop(require_any_auth, None)
        await engine.dispose()

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["counts"]["ingress_queue_ignored"] == 2  # ignored-gone-old and -new
    assert data["counts"]["ingress_queue_gone"] == 2
    assert "ingress_queue_dismissed" not in data["counts"]  # 0 leaves the state alone
    assert data["windows"]["ignored_queue_days"] == 7 and data["closed_queue_enabled"] is False
    assert left == ALL_IDS


@integration
@pytest.mark.integration
async def test_listing_by_status_can_use_the_index():
    engine, _sessions = await _database([])
    try:
        async with engine.connect() as conn:
            from sqlalchemy import text

            names = set((await conn.execute(text(
                "SELECT indexname FROM pg_indexes WHERE tablename = 'ingress_queue'"
            ))).scalars().all())
    finally:
        await engine.dispose()
    assert "ix_ingress_queue_status" in names


def _load_migration():
    spec = importlib.util.spec_from_file_location("status_index_migration", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_is_the_single_head_after_the_episode_catalogue():
    migration = _load_migration()
    assert migration.revision == "e59b1c2d3f4a"
    assert migration.down_revision == "d48a0b1c2d3e"
    revising = [p.name for p in VERSIONS.glob("*.py")
                if "down_revision: Union[str, None] = 'd48a0b1c2d3e'" in p.read_text(encoding="utf-8")]
    assert revising == [MIGRATION.name]
    # The deleted-records table (D15) is the one migration after it.
    assert [p.name for p in VERSIONS.glob("*.py")
            if "down_revision: Union[str, None] = 'e59b1c2d3f4a'" in p.read_text(encoding="utf-8")] == [
        "f1a2b3c4d5e6_deleted_records.py"
    ]


def test_migration_matches_the_model_and_downgrades():
    from db.models import IngressQueueItem

    migration = _load_migration()
    op = MagicMock()
    migration.op = op
    migration.upgrade()
    migration.downgrade()
    up, down = (str(call.args[0]) for call in op.execute.call_args_list)
    assert up == "CREATE INDEX IF NOT EXISTS ix_ingress_queue_status ON ingress_queue (status)"
    assert down == "DROP INDEX IF EXISTS ix_ingress_queue_status"
    indexes = {index.name: [c.name for c in index.columns] for index in IngressQueueItem.__table__.indexes}
    assert indexes["ix_ingress_queue_status"] == ["status"]


def test_gone_note_matches_the_queue_service():
    from services.ingress_queue_service import IngressQueueService

    assert retention_service.GONE_NOTE == IngressQueueService.MISSING_CLEARED_NOTE
