"""A record of what was deleted (D15): snapshots taken with each catalog delete,
the Activity page's Deleted list, restoring, retention and the migration.

Runs on the in-memory FakeSession (tests/fake_db.py): it does not apply
foreign keys, so the tests clear the links a real delete sets to null
themselves.
"""

import importlib.util
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

from db.models import (
    DeletedRecord, Disc, DiscMediaLink, DiscSet, GenericDataStore, Loan, MediaFile, Movie,
    ReleaseContent, Series, Tape, TapeMediaLink,
)
from services import deleted_records
from tests.fake_db import FakeSession

VERSIONS = Path(__file__).resolve().parents[1] / "alembic" / "versions"
MIGRATION = VERSIONS / "f1a2b3c4d5e6_deleted_records.py"
T0 = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)


def _file(file_id, **links):
    return MediaFile(id=file_id, file_path=f"/library/{file_id}.mkv", file_name=f"{file_id}.mkv", **links)


def _loose_disc_world():
    release = DiscSet(id="rel-loose", title="Heat", packaging="loose", raw_data={})
    disc = Disc(
        id="disc-1", title="Heat", format="BLURAY", barcode="085391163121", set_id="rel-loose",
        rip_intent="rip", raw_data={"title": "Heat", "photos": ["front.jpg"], "ripQueuedAt": "2026-11-01"},
        created_at=T0,
    )
    return [
        release, disc,
        DiscMediaLink(disc_id="disc-1", media_type="movie", media_id="m1"),
        Loan(id="loan-1", item_type="disc", item_id="disc-1", borrower="Sam", loaned_on=date(2026, 11, 3)),
        _file("f1", disc_id="disc-1", release_id="rel-loose", source_kind="disc"),
        _file("f2", disc_id="disc-1", release_id="rel-loose", source_kind="disc"),
    ]


@pytest.fixture()
def app():
    from main import app as fastapi_app
    return fastapi_app


def _wire(app, session):
    from api.mobile_auth import require_any_auth
    from db.database import get_db

    async def override_db():
        yield session

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[require_any_auth] = lambda: MagicMock()


# ---------------------------------------------------------------------------
# rows <-> JSON
# ---------------------------------------------------------------------------

def test_a_row_round_trips_through_its_json_snapshot():
    loan = Loan(id="l1", item_type="disc", item_id="d1", borrower="Sam", loaned_on=date(2026, 11, 3), created_at=T0)
    values = deleted_records.column_values(loan)
    assert values["loaned_on"] == "2026-11-03" and values["created_at"] == T0.isoformat()
    back = deleted_records.row_from_values(Loan, values)
    assert back.loaned_on == date(2026, 11, 3) and back.created_at == T0 and back.borrower == "Sam"


# ---------------------------------------------------------------------------
# delete then restore, through the routes
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_deleting_a_disc_keeps_a_snapshot_and_restore_brings_it_back(app):
    session = FakeSession(_loose_disc_world())
    _wire(app, session)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            assert (await ac.delete("/api/catalog/discs/disc-1")).status_code == 200

            # What Postgres does with the foreign keys: files lose the link, title links go with the disc.
            for media_file in session.all_of(MediaFile):
                media_file.disc_id = None
                media_file.release_id = None
            for link in session.all_of(DiscMediaLink):
                session.objects.remove(link)
            assert session.all_of(Disc) == [] and session.all_of(DiscSet) == []  # loose release dropped too
            assert session.all_of(Loan) == []

            [entry] = session.all_of(DeletedRecord)
            assert (entry.kind, entry.record_id, entry.name) == ("disc", "disc-1", "Heat")
            assert entry.data["raw_data"]["photos"] == ["front.jpg"]
            assert sorted(entry.links["files"]) == ["f1", "f2"]
            assert entry.links["release"]["packaging"] == "loose"

            listing = (await ac.get("/api/activity/deleted")).json()
            assert listing["total"] == 1
            item = listing["items"][0]
            assert item["kindLabel"] == "Disc" and item["canRestore"] is True
            assert item["linked"] == "2 files, 1 title link, 1 loan"

            # Meanwhile one file was linked to another disc.
            session.add(Disc(id="disc-2", title="Other", set_id=None, raw_data={}))
            next(f for f in session.all_of(MediaFile) if f.id == "f2").disc_id = "disc-2"

            resp = await ac.post(f"/api/activity/deleted/{entry.id}/restore")
            assert resp.status_code == 200, resp.text
            data = resp.json()["data"]
    finally:
        app.dependency_overrides.clear()

    disc = next(d for d in session.all_of(Disc) if d.id == "disc-1")
    assert disc.raw_data["photos"] == ["front.jpg"] and disc.raw_data["ripQueuedAt"] == "2026-11-01"
    assert disc.set_id == "rel-loose"
    assert [r.id for r in session.all_of(DiscSet)] == ["rel-loose"]
    f1 = next(f for f in session.all_of(MediaFile) if f.id == "f1")
    assert (f1.disc_id, f1.release_id) == ("disc-1", "rel-loose")
    assert [(l.media_type, l.media_id) for l in session.all_of(DiscMediaLink)] == [("movie", "m1")]
    assert [l.borrower for l in session.all_of(Loan)] == ["Sam"]
    assert data["problems"] == [
        "1 file linked to this disc is linked to something else now, so it was left there."
    ]
    assert "Restored Heat." in data["message"]
    assert entry.restored_at is not None


@pytest.mark.asyncio
async def test_restore_is_refused_when_the_id_is_in_use_again_and_changes_nothing(app):
    session = FakeSession([Movie(id="m1", title="Heat", imdb_id="tt0113277", raw_data={"title": "Heat"})])
    _wire(app, session)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            assert (await ac.delete("/api/catalog/movies/m1")).status_code == 200
            [entry] = session.all_of(DeletedRecord)
            session.add(Movie(id="m1", title="Heat (new)", raw_data={}))
            refused = await ac.post(f"/api/activity/deleted/{entry.id}/restore")
            again = await ac.post("/api/activity/deleted/nope/restore")
    finally:
        app.dependency_overrides.clear()

    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "ID_TAKEN"
    assert [m.title for m in session.all_of(Movie)] == ["Heat (new)"]
    assert entry.restored_at is None
    assert again.status_code == 404


@pytest.mark.asyncio
async def test_a_title_re_added_under_another_id_is_not_restored_twice():
    session = FakeSession([Movie(id="m1", title="Heat", imdb_id="tt0113277", raw_data={})])
    entry = await deleted_records.record_title(session, "movie", session.all_of(Movie)[0])
    session.objects.remove(session.all_of(Movie)[0])
    session.add(Movie(id="m2", title="Heat", imdb_id="tt0113277", raw_data={}))
    with pytest.raises(deleted_records.RestoreError) as caught:
        await deleted_records.restore(session, entry.id)
    assert caught.value.code == "DUPLICATE"
    assert [m.id for m in session.all_of(Movie)] == ["m2"]


@pytest.mark.asyncio
async def test_a_series_comes_back_with_its_files_and_a_note_about_episodes():
    from db.models import Episode, Season

    session = FakeSession([
        Series(id="s1", title="Columbo", raw_data={"title": "Columbo"}, episodes_synced_at=T0),
        Season(id="se1", series_id="s1", series_title="Columbo", season_number=1),
        Episode(id="e1", series_id="s1", season_id="se1", series_title="Columbo", season_number=1, episode_number=1),
        _file("f1", series_id="s1"),
        _file("gone-file", series_id="s1"),
    ])
    entry = await deleted_records.record_title(session, "series", session.all_of(Series)[0])
    assert entry.links == {"files": ["f1", "gone-file"], "seasons": 1, "episodes": 1}
    # The delete: series gone, its seasons cascade, files lose the link, one file left the index.
    for obj in list(session.objects):
        if isinstance(obj, (Series, Season, Episode)) or getattr(obj, "id", None) == "gone-file":
            session.objects.remove(obj)
    session.all_of(MediaFile)[0].series_id = None

    result = await deleted_records.restore(session, entry.id)
    series = session.all_of(Series)[0]
    assert series.title == "Columbo" and series.episodes_synced_at is None
    assert session.all_of(MediaFile)[0].series_id == "s1"
    assert result["problems"] == [
        "Its seasons and episodes were not kept. Fetch them again from the title's Episodes tab.",
        "1 file linked to this title is no longer in the library index.",
    ]
    with pytest.raises(deleted_records.RestoreError) as caught:
        await deleted_records.restore(session, entry.id)
    assert caught.value.code == "ALREADY_RESTORED"


@pytest.mark.asyncio
async def test_a_tape_whose_box_was_deleted_comes_back_without_it():
    session = FakeSession([
        Tape(id="t1", title="Holiday 1998", set_id="box-1", raw_data={"title": "Holiday 1998", "setId": "box-1"}),
        TapeMediaLink(tape_id="t1", media_type="movie", media_id="m1"),
    ])
    entry = await deleted_records.record_tape(session, session.all_of(Tape)[0])
    session.objects = [entry]
    result = await deleted_records.restore(session, entry.id)
    tape = session.all_of(Tape)[0]
    assert tape.set_id is None and "setId" not in tape.raw_data
    assert len(session.all_of(TapeMediaLink)) == 1
    assert result["problems"] == ["The box it was in has been deleted, so it is back without a box."]


@pytest.mark.asyncio
async def test_an_empty_release_and_its_contents_come_back(app):
    session = FakeSession([
        DiscSet(id="r1", title="Alien Anthology", packaging="box_set", raw_data={"photos": ["box.jpg"]}),
        ReleaseContent(id="c1", release_id="r1", media_type="movie", media_id="m1"),
    ])
    entry = await deleted_records.record_release(session, session.all_of(DiscSet)[0])
    session.objects = [o for o in session.objects if isinstance(o, DeletedRecord)]
    await deleted_records.restore(session, entry.id)
    assert session.all_of(DiscSet)[0].raw_data == {"photos": ["box.jpg"]}
    assert [c.id for c in session.all_of(ReleaseContent)] == ["c1"]


@pytest.mark.asyncio
async def test_wishlist_and_location_deletes_are_kept_and_restored(app):
    session = FakeSession([
        GenericDataStore(id="w1", collection="wishlist", data={"id": "w1", "title": "Ran", "format": "BLURAY"}),
        GenericDataStore(id="Box:MED0001", collection="storage_locations",
                         data={"storageType": "Box", "storageId": "MED0001", "name": "Hall closet"}),
    ])
    _wire(app, session)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            assert (await ac.delete("/api/wishlist/w1")).status_code == 200
            assert (await ac.delete("/api/storage-locations/Box/MED0001")).status_code == 200
            assert session.all_of(GenericDataStore) == []
            items = (await ac.get("/api/activity/deleted")).json()["items"]
            assert {(i["kindLabel"], i["name"]) for i in items} == {
                ("Wishlist entry", "Ran"), ("Location", "Box MED0001 (Hall closet)"),
            }
            for item in items:
                assert (await ac.post(f"/api/activity/deleted/{item['id']}/restore")).status_code == 200
    finally:
        app.dependency_overrides.clear()

    restored = {row.id: row for row in session.all_of(GenericDataStore)}
    assert restored["w1"].collection == "wishlist" and restored["w1"].data["format"] == "BLURAY"
    assert restored["Box:MED0001"].data["name"] == "Hall closet"


@pytest.mark.asyncio
async def test_the_deleted_list_needs_sign_in(app):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        assert (await ac.get("/api/activity/deleted")).status_code == 401


def test_the_summary_names_what_was_linked():
    assert deleted_records.links_summary("disc", {"files": ["a"], "titles": [], "loans": [{}, {}]}) == "1 file, 2 loans"
    assert deleted_records.links_summary("series", {"files": [], "episodes": 12}) == "12 episodes"
    assert deleted_records.links_summary("wishlist", {}) is None


# ---------------------------------------------------------------------------
# retention
# ---------------------------------------------------------------------------

def test_retention_purges_snapshots_after_the_window():
    from services.retention_service import retention_targets

    targets = retention_targets(T0, history_days=180, completed_queue_days=90, deleted_records_days=180)
    model, where = targets["deleted_records"]
    assert model is DeletedRecord
    compiled = where.compile()
    assert T0 - timedelta(days=180) in compiled.params.values()
    assert "deleted_records" not in retention_targets(T0, history_days=1, completed_queue_days=1, deleted_records_days=0)


def test_the_retention_window_defaults_to_180_days():
    from config.settings import LibrarySettings

    assert LibrarySettings().retention_deleted_records_days == 180


# ---------------------------------------------------------------------------
# migration
# ---------------------------------------------------------------------------

def _load_migration():
    spec = importlib.util.spec_from_file_location("deleted_records_migration", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_is_the_single_head():
    migration = _load_migration()
    assert migration.revision == "f1a2b3c4d5e6"
    assert migration.down_revision == "e59b1c2d3f4a"
    assert [p.name for p in VERSIONS.glob("*.py")
            if "down_revision: Union[str, None] = 'f1a2b3c4d5e6'" in p.read_text(encoding="utf-8")] == []


def test_migration_table_and_indexes_match_the_model():
    from db.models import Base

    migration = _load_migration()
    op = MagicMock()
    migration.op = op
    migration.upgrade()

    [call] = op.create_table.call_args_list
    assert call.args[0] == "deleted_records"
    model = Base.metadata.tables["deleted_records"]
    columns = {c.name: c for c in call.args[1:] if hasattr(c, "nullable") and hasattr(c, "type")}
    assert set(columns) == set(model.c.keys())
    for name, column in columns.items():
        assert type(column.type).__name__ == type(model.c[name].type).__name__, name
        if not model.c[name].primary_key:
            assert column.nullable == model.c[name].nullable, name

    created = {c.args[0]: (c.args[1], list(c.args[2])) for c in op.create_index.call_args_list}
    assert created == migration.INDEXES
    assert {i.name: [c.name for c in i.columns] for i in model.indexes} == {
        name: columns for name, (_table, columns) in migration.INDEXES.items()
    }


def test_downgrade_drops_what_upgrade_created():
    migration = _load_migration()
    op = MagicMock()
    migration.op = op
    migration.downgrade()
    assert {c.args[0] for c in op.drop_index.call_args_list} == set(migration.INDEXES)
    assert [c.args[0] for c in op.drop_table.call_args_list] == ["deleted_records"]
