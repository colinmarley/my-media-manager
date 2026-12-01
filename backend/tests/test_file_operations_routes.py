"""
Routes in api/file_operations.py (/api/files/rename, /move, /delete,
/folders/*) run against a real FileSystemManager over temporary folders.

Covers confinement to the allowed roots (outside paths, ``..``, symlinks),
missing files, name collisions and the merge move. No real media, no network.
test_file_endpoint_safety.py covers validate_path_security itself and sign-in.
"""

import os
from unittest.mock import MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

from config.settings import settings
from services import filesystem_manager as fsm_module
from services import storage_paths
from services.filesystem_manager import FileSystemManager


@pytest.fixture()
def roots(tmp_path, monkeypatch):
    library = tmp_path / "library"
    ingest = tmp_path / "ingest"
    outside = tmp_path / "outside"
    for folder in (library, ingest, outside):
        folder.mkdir()
    monkeypatch.setattr(settings, "allowed_base_paths", [])
    for name in ("home_videos_path", "tape_ingest_ingress_folder", "tape_archive_path", "media_archive_path"):
        monkeypatch.setattr(settings, name, "")
    monkeypatch.setattr(settings, "use_trash_for_deletes", False)
    storage_paths.set_overrides({
        storage_paths.LIBRARY_ROOT_KEY: str(library),
        storage_paths.INGEST_ROOTS_KEY: [str(ingest)],
    })
    yield {"library": library, "ingest": ingest, "outside": outside}
    storage_paths.clear_overrides()


@pytest.fixture()
async def client(roots):
    from api.mobile_auth import require_any_auth
    from main import app

    async def signed_in():
        return MagicMock()

    previous = getattr(app.state, "file_manager", None)
    app.state.file_manager = FileSystemManager()
    app.dependency_overrides[require_any_auth] = signed_in
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            yield ac
    finally:
        app.dependency_overrides.pop(require_any_auth, None)
        app.state.file_manager = previous


def _file(path, content=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _symlink_or_skip(target, link, is_dir):
    try:
        os.symlink(target, link, target_is_directory=is_dir)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available here")


# ---------------------------------------------------------------------------
# Delete
# ---------------------------------------------------------------------------

class TestDelete:
    async def test_deletes_a_file_inside_a_root(self, client, roots):
        victim = _file(roots["ingest"] / "old.mkv")
        resp = await client.post("/api/files/delete", json={"filePath": str(victim), "useTrash": False})
        assert resp.status_code == 200
        assert resp.json()["data"]["method"] == "permanent"
        assert not victim.exists()

    async def test_deletes_a_folder_inside_a_root(self, client, roots):
        _file(roots["library"] / "Movies" / "Heat (1995)" / "Heat.mkv")
        folder = roots["library"] / "Movies" / "Heat (1995)"
        resp = await client.post("/api/files/delete", json={"filePath": str(folder), "useTrash": False})
        assert resp.status_code == 200
        assert resp.json()["data"]["type"] == "directory"
        assert not folder.exists()

    async def test_trash_is_used_when_asked_and_enabled(self, client, roots, monkeypatch):
        trashed = []
        monkeypatch.setattr(settings, "use_trash_for_deletes", True)
        monkeypatch.setattr(fsm_module, "send2trash", trashed.append)
        victim = _file(roots["ingest"] / "old.mkv")
        resp = await client.post("/api/files/delete", json={"filePath": str(victim), "useTrash": True})
        assert resp.status_code == 200
        assert resp.json()["data"]["method"] == "trash"
        assert trashed == [str(victim)]

    async def test_outside_the_roots_is_a_403_and_the_file_stays(self, client, roots):
        victim = _file(roots["outside"] / "keep.mkv")
        resp = await client.post("/api/files/delete", json={"filePath": str(victim), "useTrash": False})
        assert resp.status_code == 403
        assert resp.json()["detail"]["code"] == "INVALID_PATH"
        assert victim.exists()

    async def test_dot_dot_out_of_a_root_is_a_403(self, client, roots):
        victim = _file(roots["outside"] / "keep.mkv")
        sneaky = os.path.join(str(roots["library"]), "..", "outside", "keep.mkv")
        resp = await client.post("/api/files/delete", json={"filePath": sneaky, "useTrash": False})
        assert resp.status_code == 403
        assert victim.exists()

    async def test_symlink_pointing_outside_is_a_403(self, client, roots):
        victim = _file(roots["outside"] / "keep.mkv")
        link = roots["library"] / "link.mkv"
        _symlink_or_skip(victim, link, False)
        resp = await client.post("/api/files/delete", json={"filePath": str(link), "useTrash": False})
        assert resp.status_code == 403
        assert victim.exists()

    async def test_the_root_folder_itself_cannot_be_deleted_from_outside(self, client, roots):
        resp = await client.post("/api/files/delete", json={"filePath": str(roots["outside"]), "useTrash": False})
        assert resp.status_code == 403
        assert roots["outside"].exists()

    async def test_missing_file_is_a_400(self, client, roots):
        resp = await client.post(
            "/api/files/delete", json={"filePath": str(roots["ingest"] / "gone.mkv"), "useTrash": False},
        )
        assert resp.status_code == 400
        assert resp.json()["detail"]["code"] == "OPERATION_FAILED"

    async def test_relative_path_is_a_403(self, client, roots):
        resp = await client.post("/api/files/delete", json={"filePath": "ingest/old.mkv", "useTrash": False})
        assert resp.status_code == 403


# ---------------------------------------------------------------------------
# Move
# ---------------------------------------------------------------------------

class TestMove:
    async def test_moves_a_file_and_creates_the_destination_folder(self, client, roots):
        src = _file(roots["ingest"] / "Heat.mkv", b"heat")
        dst = roots["library"] / "Movies" / "Heat (1995)" / "Heat (1995).mkv"
        resp = await client.post("/api/files/move", json={"sourcePath": str(src), "destinationPath": str(dst)})
        assert resp.status_code == 200
        assert resp.json()["data"]["operation"] == "move"
        assert not src.exists()
        assert dst.read_bytes() == b"heat"

    async def test_existing_destination_is_a_400_and_nothing_changes(self, client, roots):
        src = _file(roots["ingest"] / "a.mkv", b"new")
        dst = _file(roots["library"] / "a.mkv", b"old")
        resp = await client.post("/api/files/move", json={"sourcePath": str(src), "destinationPath": str(dst)})
        assert resp.status_code == 400
        assert src.read_bytes() == b"new"
        assert dst.read_bytes() == b"old"

    async def test_merge_never_overwrites_an_existing_file(self, client, roots):
        src = _file(roots["ingest"] / "a.mkv", b"new")
        dst = _file(roots["library"] / "a.mkv", b"old")
        resp = await client.post(
            "/api/files/move",
            json={"sourcePath": str(src), "destinationPath": str(dst), "mergeContents": True},
        )
        assert resp.status_code == 400
        assert src.read_bytes() == b"new"
        assert dst.read_bytes() == b"old"

    async def test_merge_moves_folder_contents_and_skips_collisions(self, client, roots):
        src = roots["ingest"] / "Heat (1995)"
        _file(src / "Heat.mkv", b"main")
        _file(src / "extras" / "trailer.mkv", b"trailer")
        _file(src / "poster.jpg", b"new poster")
        dst = roots["library"] / "Heat (1995)"
        _file(dst / "poster.jpg", b"old poster")
        _file(dst / "extras" / "featurette.mkv", b"feat")

        resp = await client.post(
            "/api/files/folders/move",
            json={"sourcePath": str(src), "destinationPath": str(dst), "mergeContents": True},
        )
        assert resp.status_code == 200
        assert resp.json()["data"]["operation"] == "merge_partial"
        assert (dst / "Heat.mkv").read_bytes() == b"main"
        assert (dst / "extras" / "trailer.mkv").read_bytes() == b"trailer"
        assert (dst / "extras" / "featurette.mkv").exists()
        # The colliding file is left where it was, not overwritten.
        assert (dst / "poster.jpg").read_bytes() == b"old poster"
        assert (src / "poster.jpg").read_bytes() == b"new poster"

    async def test_merge_of_a_fully_moved_folder_removes_the_source(self, client, roots):
        src = roots["ingest"] / "Heat (1995)"
        _file(src / "Heat.mkv")
        dst = roots["library"] / "Heat (1995)"
        dst.mkdir()
        resp = await client.post(
            "/api/files/folders/move",
            json={"sourcePath": str(src), "destinationPath": str(dst), "mergeContents": True},
        )
        assert resp.status_code == 200
        assert resp.json()["data"]["operation"] == "merge_and_remove"
        assert not src.exists()

    async def test_existing_folder_without_merge_is_a_400(self, client, roots):
        src = roots["ingest"] / "A"
        _file(src / "a.mkv")
        dst = roots["library"] / "A"
        dst.mkdir()
        resp = await client.post("/api/files/folders/move", json={"sourcePath": str(src), "destinationPath": str(dst)})
        assert resp.status_code == 400
        assert (src / "a.mkv").exists()

    @pytest.mark.parametrize("which", ["source", "destination"])
    async def test_either_end_outside_the_roots_is_a_403(self, client, roots, which):
        inside = _file(roots["ingest"] / "a.mkv")
        outside = _file(roots["outside"] / "b.mkv")
        body = (
            {"sourcePath": str(outside), "destinationPath": str(roots["library"] / "b.mkv")}
            if which == "source"
            else {"sourcePath": str(inside), "destinationPath": str(roots["outside"] / "a.mkv")}
        )
        resp = await client.post("/api/files/move", json=body)
        assert resp.status_code == 403
        assert inside.exists() and outside.exists()
        assert not (roots["library"] / "b.mkv").exists()
        assert not (roots["outside"] / "a.mkv").exists()

    async def test_destination_with_dot_dot_is_a_403(self, client, roots):
        src = _file(roots["ingest"] / "a.mkv")
        dst = os.path.join(str(roots["library"]), "..", "outside", "a.mkv")
        resp = await client.post("/api/files/move", json={"sourcePath": str(src), "destinationPath": dst})
        assert resp.status_code == 403
        assert src.exists()

    async def test_destination_through_a_symlinked_folder_is_a_403(self, client, roots):
        src = _file(roots["ingest"] / "a.mkv")
        link = roots["library"] / "escape"
        _symlink_or_skip(roots["outside"], link, True)
        resp = await client.post(
            "/api/files/move", json={"sourcePath": str(src), "destinationPath": str(link / "a.mkv")},
        )
        assert resp.status_code == 403
        assert src.exists()
        assert not (roots["outside"] / "a.mkv").exists()

    async def test_missing_source_is_a_400(self, client, roots):
        resp = await client.post(
            "/api/files/move",
            json={"sourcePath": str(roots["ingest"] / "gone.mkv"), "destinationPath": str(roots["library"] / "x.mkv")},
        )
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# Rename
# ---------------------------------------------------------------------------

class TestRename:
    async def test_renames_and_keeps_the_extension(self, client, roots):
        src = _file(roots["ingest"] / "heat.mkv")
        resp = await client.post("/api/files/rename", json={"currentPath": str(src), "newName": "Heat (1995)"})
        assert resp.status_code == 200
        assert not src.exists()
        assert (roots["ingest"] / "Heat (1995).mkv").exists()

    async def test_name_already_taken_is_a_400(self, client, roots):
        src = _file(roots["ingest"] / "a.mkv", b"a")
        taken = _file(roots["ingest"] / "b.mkv", b"b")
        resp = await client.post("/api/files/rename", json={"currentPath": str(src), "newName": "b.mkv"})
        assert resp.status_code == 400
        assert src.read_bytes() == b"a" and taken.read_bytes() == b"b"

    @pytest.mark.parametrize("new_name", [
        "../outside/a.mkv", "sub/a.mkv", "..\\outside\\a.mkv", "..", ".", "",
    ])
    async def test_a_name_with_a_path_in_it_is_refused(self, client, roots, new_name):
        src = _file(roots["ingest"] / "a.mkv")
        _file(roots["ingest"] / "sub" / "keep.txt")
        resp = await client.post("/api/files/rename", json={"currentPath": str(src), "newName": new_name})
        assert resp.status_code in (400, 403)
        assert src.exists()
        assert not (roots["outside"] / "a.mkv").exists()
        assert not (roots["ingest"] / "sub" / "a.mkv").exists()

    async def test_an_absolute_name_is_refused(self, client, roots):
        src = _file(roots["ingest"] / "a.mkv")
        resp = await client.post(
            "/api/files/rename", json={"currentPath": str(src), "newName": str(roots["outside"] / "a.mkv")},
        )
        assert resp.status_code in (400, 403)
        assert src.exists()
        assert not (roots["outside"] / "a.mkv").exists()

    async def test_outside_the_roots_is_a_403(self, client, roots):
        src = _file(roots["outside"] / "a.mkv")
        resp = await client.post("/api/files/rename", json={"currentPath": str(src), "newName": "b"})
        assert resp.status_code == 403
        assert src.exists()

    async def test_missing_file_is_a_400(self, client, roots):
        resp = await client.post(
            "/api/files/rename", json={"currentPath": str(roots["ingest"] / "gone.mkv"), "newName": "b"},
        )
        assert resp.status_code == 400

    async def test_folder_rename(self, client, roots):
        folder = roots["library"] / "Heat"
        folder.mkdir()
        resp = await client.post(
            "/api/files/folders/rename", json={"currentPath": str(folder), "newName": "Heat (1995)"},
        )
        assert resp.status_code == 200
        assert (roots["library"] / "Heat (1995)").is_dir()


# ---------------------------------------------------------------------------
# Create and list folders
# ---------------------------------------------------------------------------

class TestFolders:
    async def test_creates_a_folder_inside_a_root(self, client, roots):
        resp = await client.post(
            "/api/files/folders/create", json={"parentPath": str(roots["library"]), "folderName": "Movies"},
        )
        assert resp.status_code == 200
        assert (roots["library"] / "Movies").is_dir()

    @pytest.mark.parametrize("folder_name", ["../outside/new", "..\\outside\\new"])
    async def test_creating_outside_a_root_is_a_403(self, client, roots, folder_name):
        resp = await client.post(
            "/api/files/folders/create", json={"parentPath": str(roots["library"]), "folderName": folder_name},
        )
        if "\\" in folder_name and os.sep == "/":
            # A backslash is an ordinary character in a POSIX name: it stays inside.
            assert not (roots["outside"] / "new").exists()
            return
        assert resp.status_code == 403
        assert not (roots["outside"] / "new").exists()

    async def test_lists_a_folder(self, client, roots):
        _file(roots["ingest"] / "b.srt")
        (roots["ingest"] / "a-folder").mkdir()
        resp = await client.post("/api/files/folders/list", json={"path": str(roots["ingest"])})
        assert resp.status_code == 200
        names = [item["name"] for item in resp.json()["data"]["items"]]
        assert names == ["a-folder", "b.srt"]  # folders first

    async def test_listing_outside_a_root_is_a_403(self, client, roots):
        resp = await client.post("/api/files/folders/list", json={"path": str(roots["outside"])})
        assert resp.status_code == 403

    async def test_listing_a_missing_folder_is_a_400(self, client, roots):
        resp = await client.post("/api/files/folders/list", json={"path": str(roots["ingest"] / "gone")})
        assert resp.status_code == 400
