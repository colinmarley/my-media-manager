"""Filing an extra into its Jellyfin type folder: the organizer creates the folder, moves the file
and its ripper sidecars under the new name, writes no episode .nfo for it and keeps the title's own
.nfo at the title level; the compliance scan leaves such files alone."""

import itertools
import os
from types import SimpleNamespace

import pytest

from services import storage_paths
from services.file_organization_service import FileOrganizationService
from services.filesystem_manager import FileSystemManager
from services.ingest_operations import OperationRecorder
from services.library_compliance_service import LibraryComplianceService

SHOW = "TV Shows/Burn Notice (2007) [imdbid-tt0810788]"


@pytest.fixture(autouse=True)
def _roots(tmp_path):
    (tmp_path / "library").mkdir()
    (tmp_path / "ingest").mkdir()
    storage_paths.set_overrides({
        storage_paths.LIBRARY_ROOT_KEY: os.fspath(tmp_path / "library"),
        storage_paths.INGEST_ROOTS_KEY: [os.fspath(tmp_path / "ingest")],
    })
    yield
    storage_paths.clear_overrides()


class _Log:
    """Records what an OperationRecorder writes."""

    def __init__(self):
        self.rows = {}
        self._ids = itertools.count(1)

    async def start(self, **fields):
        op_id = f"op{next(self._ids)}"
        self.rows[op_id] = dict(fields, status="planned")
        return op_id

    async def finish(self, op_id, **fields):
        self.rows[op_id].update(fields)


def _ripped(tmp_path, name, nfo_title):
    folder = tmp_path / "ingest" / "Burn Notice" / "Season 01"
    folder.mkdir(parents=True, exist_ok=True)
    video = folder / name
    video.write_bytes(b"video")
    stem = os.path.splitext(name)[0]
    (folder / f"{stem}.nfo").write_text(f"<movie>\n  <title>{nfo_title}</title>\n</movie>\n", encoding="utf-8")
    (folder / f"{stem}.en.srt").write_bytes(b"1")
    (folder / f"{stem}0.nfo").write_bytes(b"another stem")  # not this file's sidecar
    return video


async def _organize(tmp_path, source, proposed, media_type, media, log=None):
    library = tmp_path / "library"
    library.mkdir(exist_ok=True)
    service = FileOrganizationService(
        filesystem_manager=FileSystemManager(), jellyfin_dest_base=os.fspath(library), operation_log=log,
    )
    assignment = {"id": "a1", "queueItemId": "q1", "mediaType": media_type, "proposedPath": proposed,
                  "sourceFile": {"filePath": os.fspath(source)}}
    result = await service.organize_assignment(assignment, media)
    assert result["success"], result
    return library, result


async def test_a_season_extra_is_filed_in_its_folder_with_its_sidecars(tmp_path):
    source = _ripped(tmp_path, "Burn Notice (2007)-clip.mkv", "Burn Notice-clip")
    log = _Log()
    library, result = await _organize(
        tmp_path, source, f"{SHOW}/Season 01/clips/Clip.mkv", "episode",
        {"seriesTitle": "Burn Notice", "year": 2007}, log=log,
    )
    clips = library / SHOW / "Season 01" / "clips"
    assert sorted(os.listdir(clips)) == ["Clip.en.srt", "Clip.mkv", "Clip.nfo"]
    assert (clips / "Clip.mkv").read_bytes() == b"video"
    # The ripper's nfo came along under the new name and title; no episodedetails was written.
    assert (clips / "Clip.nfo").read_text(encoding="utf-8") == "<movie>\n  <title>Clip</title>\n</movie>\n"
    assert sorted(os.listdir(source.parent)) == ["Burn Notice (2007)-clip0.nfo"]
    # The show's nfo describes the series folder, not the season or extras folder.
    assert (library / SHOW / "tvshow.nfo").is_file()
    assert not (library / SHOW / "Season 01" / "tvshow.nfo").exists()
    assert result["operations"][0]["destination"].replace("\\", "/").endswith("Season 01/clips/Clip.mkv")
    assert len(result["operations"][0]["sidecars"]) == 2

    moves = [row for row in log.rows.values() if row["op"] == "move"]
    mkdirs = [row for row in log.rows.values() if row["op"] == "mkdir"]
    assert len(moves) == 3 and all(row["status"] == "done" for row in moves)
    assert any(row["dst"].replace("\\", "/").endswith("Season 01/clips") for row in mkdirs)
    nfo_move = next(row for row in moves if row["dst"].endswith("Clip.nfo"))
    # Recorded at the size it has after the title change, so an undo's size check passes.
    assert nfo_move["size_before"] == os.path.getsize(clips / "Clip.nfo")


async def test_a_series_extra_is_filed_at_the_series_level(tmp_path):
    source = _ripped(tmp_path, "Burn Notice (2007)-featurette.mkv", "Burn Notice-featurette")
    library, _ = await _organize(
        tmp_path, source, f"{SHOW}/featurettes/Making Of.mkv", "episode",
        {"seriesTitle": "Burn Notice", "year": 2007},
    )
    assert sorted(os.listdir(library / SHOW / "featurettes")) == ["Making Of.en.srt", "Making Of.mkv", "Making Of.nfo"]
    assert (library / SHOW / "tvshow.nfo").is_file()
    assert sorted(os.listdir(library / SHOW)) == ["featurettes", "tvshow.nfo"]


async def test_a_movie_extra_leaves_the_movie_nfo_in_the_title_folder(tmp_path):
    source = _ripped(tmp_path, "Heat (1995)-deletedscene.mkv", "Heat-deletedscene")
    title = "Movies/Heat (1995) [imdbid-tt0113277]"
    library, _ = await _organize(
        tmp_path, source, f"{title}/deleted scenes/Deleted Scene.mkv", "movie", {"title": "Heat", "year": 1995},
    )
    assert (library / title / "movie.nfo").is_file()
    assert sorted(os.listdir(library / title / "deleted scenes")) == [
        "Deleted Scene.en.srt", "Deleted Scene.mkv", "Deleted Scene.nfo"]


async def test_an_episode_keeps_its_own_nfo_and_leaves_the_rippers_behind(tmp_path):
    source = _ripped(tmp_path, "Burn Notice S01E05.mkv", "Burn Notice S01E05")
    name = "Burn Notice (2007) [imdbid-tt0810788] S01E05 Family Business"
    library, _ = await _organize(
        tmp_path, source, f"{SHOW}/Season 01/{name}.mkv", "episode",
        {"seriesTitle": "Burn Notice", "year": 2007},
    )
    season = library / SHOW / "Season 01"
    assert "episodedetails" in (season / f"{name}.nfo").read_text(encoding="utf-8")
    assert (source.parent / "Burn Notice S01E05.nfo").is_file()  # the source-folder cleanup deals with it


# -- compliance ---------------------------------------------------------------

def _compliance():
    return LibraryComplianceService(db_session_factory=None, file_manager=SimpleNamespace())


def test_extras_folders_of_a_show_are_not_flagged(tmp_path):
    show = tmp_path / "Burn Notice (2007)"
    for rel in ("Season 01/Burn Notice (2007) S01E01 Pilot.mkv", "Season 01/deleted scenes/Deleted Scene.mkv",
                "Season 01/Burn Notice (2007) 2-clip.mkv", "featurettes/Making Of.mkv",
                "behind the scenes/Cast.mkv"):
        path = show / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
    findings = _compliance()._analyze_show_folder(os.fspath(show), media_type="series")
    assert findings == [], findings


def test_extras_folders_of_a_movie_are_not_flagged_and_loose_extras_go_to_their_type_folder(tmp_path):
    movie = tmp_path / "Heat (1995)"
    for folder in ("featurettes", "deleted scenes", "behind the scenes", "other"):
        (movie / folder).mkdir(parents=True)
    (movie / "featurettes" / "Featurette.mkv").write_bytes(b"x")
    (movie / "deleted scenes" / "Deleted Scene 2.mkv").write_bytes(b"x")
    (movie / "behind the scenes" / "Behind the Scenes.mkv").write_bytes(b"x")
    service = _compliance()
    for folder in ("featurettes", "deleted scenes", "behind the scenes"):
        findings = service._analyze_movie_folder(os.fspath(movie / folder), media_type="movie")
        assert [f for f in findings if f["issueType"] == "misplaced_special_feature"] == []

    (movie / "Heat (1995).mkv").write_bytes(b"x" * 100)
    (movie / "Heat (1995)-deletedscene.mkv").write_bytes(b"x")
    findings = service._analyze_movie_folder(os.fspath(movie), media_type="movie")
    (misplaced,) = [f for f in findings if f["issueType"] == "misplaced_special_feature"]
    assert misplaced["actions"][0]["targetPath"] == os.path.join(
        os.fspath(movie), "deleted scenes", "Heat (1995)-deletedscene.mkv")
