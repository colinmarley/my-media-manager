"""POST /api/catalog/media-files/{id}/extra-type: changing the type, name or place of an extra on a
tmp_path library. The extra goes to the Jellyfin folder of its type, under a free name."""

import os
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

from db.models import AssignmentExtraFile, IngestOperation, MediaFile
from services import attention_service, extras_taxonomy, media_file_index, storage_paths
from tests.fake_db import FakeSession

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
URL = "/api/catalog/media-files/{}/extra-type"
SEASON = "TV Shows/Burn Notice (2007)/Season 01"
SCENE = f"{SEASON}/Burn Notice (2007) 8-scene.mkv"


@pytest.fixture()
def library(tmp_path):
    storage_paths.set_overrides({"jellyfinDestBase": str(tmp_path)})
    yield tmp_path
    storage_paths.clear_overrides()


@pytest.fixture()
def app(monkeypatch):
    from main import app as fastapi_app
    from services.filesystem_manager import FileSystemManager

    # Another test may have left a stand-in file manager on app.state.
    monkeypatch.setattr(fastapi_app.state, "file_manager", FileSystemManager(), raising=False)
    yield fastapi_app
    fastapi_app.dependency_overrides.clear()
    attention_service.invalidate_summary()


def _client(app, session, *, authed=True):
    from db.database import get_db
    from api.mobile_auth import require_any_auth

    async def override_db():
        yield session

    app.dependency_overrides[get_db] = override_db
    if authed:
        async def override_auth():
            return MagicMock()
        app.dependency_overrides[require_any_auth] = override_auth
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def _put(root, rel, content=b"x"):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _row(root, rel, id_="f1", **fields):
    fields.setdefault("is_available", True)
    fields.setdefault("location", "library")
    fields.setdefault("role", "extra")
    path = media_file_index.normalize_path(os.path.join(str(root), rel))
    row = MediaFile(id=id_, file_path=path, file_name=rel.rsplit("/", 1)[-1], relative_path=rel, **fields)
    row.created_at = T0
    return row


def _scene(root, **fields):
    """The 8th scene of Burn Notice season 1, with its nfo and a subtitle, linked to a disc."""
    _put(root, SCENE, b"video")
    _put(root, SCENE.replace(".mkv", ".nfo"), b"<movie>\n  <title>Burn Notice 8-scene</title>\n</movie>\n")
    _put(root, SCENE.replace(".mkv", ".en.srt"), b"1")
    _put(root, f"{SEASON}/Burn Notice (2007) 80-scene.nfo", b"other file")  # different stem: stays
    fields.setdefault("disc_id", "d1")
    fields.setdefault("series_id", "s1")
    fields.setdefault("season_number", 1)
    fields.setdefault("assignment_status", "assigned")
    return _row(root, SCENE, **fields)


async def _post(app, session, category, *, dry_run=None, file_id="f1", **extra):
    params = {} if dry_run is None else {"dryRun": "true" if dry_run else "false"}
    async with _client(app, session) as ac:
        return await ac.post(URL.format(file_id), params=params, json={"category": category, **extra})


def _listing(root, rel=SEASON):
    return sorted(os.listdir(root / rel))


# -- the name rule ---------------------------------------------------------

def test_stems_split_into_base_counter_and_suffix():
    split = extras_taxonomy.split_suffixed_stem
    assert split("Burn Notice (2007)-blooper") == {
        "base": "Burn Notice (2007)", "number": None, "suffix": "blooper", "category": "blooper"}
    assert split("The Whitest Kids U' Know (2007) 3-short") == {
        "base": "The Whitest Kids U' Know (2007)", "number": "3", "suffix": "short", "category": "short"}
    assert split("Show (2001) 2-behindthescenes")["category"] == "behind_the_scenes"
    assert split("Show (2001)-deletedscene")["category"] == "deleted_scene"
    # A number that is part of a title without a year is not a counter.
    assert split("Apollo 13-trailer")["base"] == "Apollo 13"
    assert split("Burn Notice (2007)") is None and split("Making Of") is None


def test_every_category_has_a_suffix_the_library_parser_reads_back():
    assert set(extras_taxonomy.CATEGORY_TO_SUFFIX) == set(extras_taxonomy.CATEGORIES)
    for category in extras_taxonomy.CATEGORIES:
        # A blooper is filed under Jellyfin's "other" suffix, which reads back as other.
        expected = "other" if category == "blooper" else category
        assert extras_taxonomy.classify_extra_category_from_stem(
            extras_taxonomy.suffixed_stem("Show (2001)", category)) == expected
        assert extras_taxonomy.split_suffixed_stem(
            extras_taxonomy.suffixed_stem("Show (2001)", category, 4)) == {
                "base": "Show (2001)", "number": "4",
                "suffix": extras_taxonomy.CATEGORY_TO_SUFFIX[category], "category": expected}


# -- the endpoint ----------------------------------------------------------

SHOW = "TV Shows/Burn Notice (2007)"
MOVIE = "Movies/Inception (2010)"


async def test_moves_a_suffix_named_extra_into_its_type_folder_with_its_sidecars(app, library):
    row = _scene(library)
    extra = AssignmentExtraFile(id="x1", assignment_id="a1", media_file_id="f1", category="scene", source="inferred")
    session = FakeSession([row, extra])
    attention_service.summary_cache._value, attention_service.summary_cache._sampled_at = {"x": 1}, 1e18

    resp = await _post(app, session, "featurette", dry_run=False)
    assert resp.status_code == 200, resp.text
    body = resp.json()

    folder = f"{SEASON}/featurettes"
    assert _listing(library, folder) == ["Featurette.en.srt", "Featurette.mkv", "Featurette.nfo"]
    assert _listing(library) == ["Burn Notice (2007) 80-scene.nfo", "featurettes"]  # a different stem stays
    assert (library / folder / "Featurette.mkv").read_bytes() == b"video"
    assert (library / folder / "Featurette.nfo").read_bytes() == b"<movie>\n  <title>Featurette</title>\n</movie>\n"

    assert body["applied"] is True and body["sidecarErrors"] == [] and body["nfoTitleUpdated"] is True
    assert body["currentName"] == "Burn Notice (2007) 8-scene.mkv" and body["newName"] == "Featurette.mkv"
    assert body["currentCategory"] == "scene" and body["category"] == "featurette"
    assert (body["name"], body["scope"], body["season"]) == ("Featurette", "season", 1)
    assert body["currentRelativePath"] == SCENE and body["newRelativePath"] == f"{folder}/Featurette.mkv"
    assert len(body["sidecars"]) == 2

    # Same record: id, disc link, title link and assignment survive; the path fields follow the file.
    assert row.id == "f1" and body["fileId"] == "f1" and body["file"]["id"] == "f1"
    assert row.disc_id == "d1" and row.series_id == "s1" and row.assignment_status == "assigned"
    assert row.relative_path == f"{folder}/Featurette.mkv" and row.file_path == body["newPath"]
    assert (row.role, row.season_number, row.episode_number) == ("extra", 1, None)
    assert extra.category == "featurette" and extra.source == "manual"

    ops = session.all_of(IngestOperation)
    assert sorted(o.op for o in ops) == ["mkdir", "move", "move", "move"] and {o.status for o in ops} == {"done"}
    assert len({o.batch_id for o in ops}) == 1
    assert sorted(body["operations"]) == sorted(o.id for o in ops if o.op == "move")
    assert attention_service.summary_cache.is_stale()


async def test_undo_puts_the_files_back_and_removes_the_new_folder(app, library):
    from services.canonical_rename import _SharedSession
    from services.filesystem_manager import FileSystemManager
    from services.ingest_operations import MoveUndoService

    row = _scene(library)
    session = FakeSession([row])
    before = _listing(library)
    resp = await _post(app, session, "deleted_scene", dry_run=False, name="Sam's Bar")
    assert resp.status_code == 200, resp.text
    assert (library / SEASON / "deleted scenes" / "Sam's Bar.mkv").is_file()

    (batch,) = {o.batch_id for o in session.all_of(IngestOperation)}
    result = await MoveUndoService(_SharedSession(session), FileSystemManager()).undo(batch_id=batch)
    assert result["success"] and result["filesRestored"] == 3
    assert _listing(library) == before  # the "deleted scenes" folder is gone again
    assert (library / SCENE).read_bytes() == b"video"
    assert row.relative_path == SCENE and row.role == "extra"
    assert all(o.undone_at is not None for o in session.all_of(IngestOperation))


async def test_a_default_name_is_numbered_but_a_typed_one_that_is_taken_is_refused(app, library):
    row = _scene(library)
    folder = f"{SEASON}/other"
    _put(library, f"{folder}/Blooper.mkv")
    held = _row(library, f"{folder}/Blooper 2.mkv", id_="f2")  # free on disk, held by a record
    _put(library, f"{folder}/Blooper 3.nfo")                    # a stray sidecar takes the name too
    session = FakeSession([row, held])

    preview = await _post(app, session, "blooper")
    assert preview.status_code == 200, preview.text
    assert preview.json()["newRelativePath"] == f"{folder}/Blooper 4.mkv"

    for name, clash in (("blooper", "Blooper.mkv"), ("Blooper 2", "Blooper 2.mkv"), ("Blooper 3", "Blooper 3.nfo")):
        resp = await _post(app, session, "blooper", name=name, dry_run=False)
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"]["code"] == "NAME_TAKEN" and clash in resp.json()["detail"]["message"]
    assert session.all_of(IngestOperation) == []

    resp = await _post(app, session, "blooper", name="  Gag: Reel? ", dry_run=False)
    assert resp.status_code == 200, resp.text
    assert row.relative_path == f"{folder}/Gag Reel.mkv"


async def test_a_folder_named_extra_keeps_its_name_in_the_new_folder(app, library):
    rel = f"{MOVIE}/featurettes/Making Of.mkv"
    _put(library, rel)
    row = _row(library, rel)
    session = FakeSession([row])

    resp = await _post(app, session, "behind_the_scenes", dry_run=False)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["currentCategory"] == "featurette"
    assert body["newRelativePath"] == f"{MOVIE}/behind the scenes/Making Of.mkv"
    assert (body["scope"], body["season"]) == (None, None)
    assert row.role == "extra" and not (library / MOVIE / "featurettes" / "Making Of.mkv").exists()

    # Nothing to change: same folder, same name.
    resp = await _post(app, session, "behind_the_scenes")
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "NOTHING_TO_CHANGE"
    # A rename inside the folder is a change; a name that only differs in case too.
    resp = await _post(app, session, "behind_the_scenes", name="Making Of the Dream", dry_run=False)
    assert resp.status_code == 200 and row.file_name == "Making Of the Dream.mkv"
    # A movie's extra has no season.
    resp = await _post(app, session, "trailer", scope="season", season=1)
    assert resp.status_code == 422 and resp.json()["detail"]["code"] == "BAD_PLACE"


async def test_a_default_label_name_follows_the_new_type(app, library):
    rel = f"{MOVIE}/featurettes/Featurette 2.mkv"
    _put(library, rel)
    session = FakeSession([_row(library, rel)])
    resp = await _post(app, session, "interview")
    assert resp.status_code == 200, resp.text
    assert resp.json()["newRelativePath"] == f"{MOVIE}/interviews/Interview.mkv"


async def test_a_special_feature_becomes_a_typed_extra(app, library):
    rel = f"{MOVIE}/Special Feature 2.mkv"
    _put(library, rel)
    row = _row(library, rel)
    session = FakeSession([row])
    resp = await _post(app, session, "trailer", dry_run=False)
    assert resp.status_code == 200, resp.text
    assert resp.json()["currentCategory"] is None
    assert row.relative_path == f"{MOVIE}/trailers/Trailer.mkv" and row.role == "extra"


async def test_a_misfiled_episode_becomes_an_extra_of_its_season_or_the_series(app, library):
    rel = f"{SEASON}/Burn Notice (2007) S01E05 Family Business.mkv"
    _put(library, rel)
    row = _row(library, rel, role="episode", season_number=1, episode_number=5)
    session = FakeSession([row])

    preview = await _post(app, session, "deleted_scene")
    assert preview.status_code == 200, preview.text
    assert preview.json()["newRelativePath"] == f"{SEASON}/deleted scenes/Burn Notice (2007) S01E05 Family Business.mkv"
    assert preview.json()["currentCategory"] is None

    resp = await _post(app, session, "deleted_scene", scope="series", name="Family Business (Extended)", dry_run=False)
    assert resp.status_code == 200, resp.text
    assert (resp.json()["scope"], resp.json()["season"]) == ("series", None)
    assert row.relative_path == f"{SHOW}/deleted scenes/Family Business (Extended).mkv"
    assert (row.role, row.season_number, row.episode_number) == ("extra", None, None)

    # Back into a season, by number.
    resp = await _post(app, session, "deleted_scene", season=2, dry_run=False)
    assert resp.status_code == 200, resp.text
    assert row.relative_path == f"{SHOW}/Season 02/deleted scenes/Family Business (Extended).mkv"
    assert (row.role, row.season_number) == ("extra", 2)
    # A series-level file asked for "season" scope without a number has none to use.
    resp = await _post(app, session, "deleted_scene", scope="series", dry_run=False)
    assert resp.status_code == 200
    resp = await _post(app, session, "deleted_scene", scope="season")
    assert resp.status_code == 422 and resp.json()["detail"]["code"] == "BAD_PLACE"


async def test_dry_run_is_the_default_and_changes_nothing(app, library):
    row = _scene(library)
    session = FakeSession([row])
    before = _listing(library)
    for dry_run in (None, True):
        resp = await _post(app, session, "clip", dry_run=dry_run)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["applied"] is False and body["operations"] == [] and body["nfoTitleUpdated"] is False
        assert body["currentName"] == "Burn Notice (2007) 8-scene.mkv"
        assert body["newRelativePath"] == f"{SEASON}/clips/Clip.mkv"
        assert sorted(os.path.basename(s["to"]) for s in body["sidecars"]) == ["Clip.en.srt", "Clip.nfo"]
        assert body["file"]["fileName"] == "Burn Notice (2007) 8-scene.mkv"
    assert _listing(library) == before
    assert row.relative_path == SCENE and session.commits == 0
    assert session.all_of(IngestOperation) == []


async def _refused(app, session, category, status, code, root=None, **extra):
    before = _listing(root) if root is not None else None
    for dry_run in (True, False):
        resp = await _post(app, session, category, dry_run=dry_run, **extra)
        assert resp.status_code == status, resp.text
        assert resp.json()["detail"]["code"] == code
        assert resp.json()["detail"]["message"]
    assert session.commits == 0 and session.all_of(IngestOperation) == []
    if root is not None:
        assert _listing(root) == before


async def test_refuses_an_unknown_category(app, library):
    session = FakeSession([_scene(library)])
    await _refused(app, session, "gag_reel", 422, "UNKNOWN_CATEGORY", library)
    await _refused(app, session, "", 422, "UNKNOWN_CATEGORY", library)


async def test_refuses_a_bad_name(app, library):
    session = FakeSession([_scene(library)])
    await _refused(app, session, "clip", 422, "BAD_NAME", library, name="?*:")
    await _refused(app, session, "clip", 422, "BAD_NAME", library, name="x" * 151)


async def test_refuses_a_main_file_or_a_version(app, library):
    for role in ("main", "version", None):
        await _refused(app, FakeSession([_scene(library, role=role)]), "blooper", 422, "NOT_AN_EXTRA", library)


async def test_refuses_a_file_that_is_missing(app, library):
    # Flagged missing by the last scan, though the file is there...
    flagged = _scene(library, is_available=False, missing_since=T0)
    await _refused(app, FakeSession([flagged]), "blooper", 409, "FILE_MISSING", library)
    # ...and listed as present, though it is gone.
    gone = _row(library, f"{SEASON}/Burn Notice (2007) 9-scene.mkv")
    await _refused(app, FakeSession([gone]), "blooper", 409, "FILE_MISSING", library)


async def test_refuses_a_file_outside_the_library_or_a_title_folder(app, library, tmp_path_factory):
    elsewhere = tmp_path_factory.mktemp("ingest")
    _put(elsewhere, "Burn Notice (2007) 8-scene.mkv")
    row = _row(elsewhere, "Burn Notice (2007) 8-scene.mkv", location="ingest")
    await _refused(app, FakeSession([row]), "blooper", 422, "NOT_IN_LIBRARY")
    assert os.listdir(elsewhere) == ["Burn Notice (2007) 8-scene.mkv"]

    loose = "Movies/Loose-trailer.mkv"
    _put(library, loose)
    await _refused(app, FakeSession([_row(library, loose)]), "blooper", 422, "NOT_IN_TITLE_FOLDER")


async def test_unknown_file_is_404_and_auth_is_required(app, library):
    session = FakeSession([_scene(library)])
    assert (await _post(app, session, "blooper", file_id="nope")).status_code == 404
    app.dependency_overrides.clear()
    async with _client(app, session, authed=False) as ac:
        resp = await ac.post(URL.format("f1"), params={"dryRun": "false"}, json={"category": "blooper"})
    assert resp.status_code in (401, 403)
    assert (library / SCENE).exists()
