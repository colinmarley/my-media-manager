"""
Safety checks on the endpoints that read, move or delete files:

* path validation confines file operations to the configured folders,
* every route on the file-touching routers requires a signed-in caller,
* a tape image upload cannot be written outside its tape's folder.
"""

import os
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient

from api import tape_ingest
from api.mobile_auth import require_any_auth
from config.settings import settings
from services import storage_paths
from services.filesystem_manager import FileSystemManager


# ---------------------------------------------------------------------------
# Path validation
# ---------------------------------------------------------------------------

@pytest.fixture()
def roots(tmp_path, monkeypatch):
    """A library root, an ingest root and an outside folder under tmp_path."""
    library = tmp_path / "library"
    ingest = tmp_path / "ingest"
    outside = tmp_path / "outside"
    for folder in (library, ingest, outside):
        folder.mkdir()
    monkeypatch.setattr(settings, "allowed_base_paths", [])
    for name in ("home_videos_path", "tape_ingest_ingress_folder", "tape_archive_path", "media_archive_path"):
        monkeypatch.setattr(settings, name, "")
    storage_paths.set_overrides({
        storage_paths.LIBRARY_ROOT_KEY: str(library),
        storage_paths.INGEST_ROOTS_KEY: [str(ingest)],
    })
    yield {"library": library, "ingest": ingest, "outside": outside}
    storage_paths.clear_overrides()


def test_paths_inside_the_configured_roots_are_allowed(roots):
    manager = FileSystemManager()
    assert manager.validate_path_security(str(roots["library"]))
    assert manager.validate_path_security(str(roots["library"] / "Movies" / "Heat (1995)" / "Heat.mkv"))
    assert manager.validate_path_security(str(roots["ingest"] / "new.mkv"))


def test_paths_outside_the_roots_are_rejected(roots):
    manager = FileSystemManager()
    assert not manager.validate_path_security(str(roots["outside"] / "file.mkv"))
    assert not manager.validate_path_security(str(roots["library"].parent))
    # A sibling whose name merely starts with the root's name is not inside it.
    assert not manager.validate_path_security(str(roots["library"]) + "-other")


def test_dot_dot_cannot_climb_out_of_a_root(roots):
    manager = FileSystemManager()
    escaped = os.path.join(str(roots["library"]), "..", "outside", "file.mkv")
    assert not manager.validate_path_security(escaped)


@pytest.mark.parametrize("bad", ["", "relative/file.mkv", "bad\x00name", None])
def test_empty_relative_and_null_byte_paths_are_rejected(roots, bad):
    assert not FileSystemManager().validate_path_security(bad)


def test_symlink_out_of_a_root_is_rejected(roots):
    link = roots["library"] / "link"
    try:
        os.symlink(roots["outside"], link, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available here")
    assert not FileSystemManager().validate_path_security(str(link / "file.mkv"))


def test_base_paths_from_settings_are_allowed(roots, monkeypatch):
    monkeypatch.setattr(settings, "allowed_base_paths", [str(roots["outside"])])
    assert FileSystemManager().validate_path_security(str(roots["outside"] / "file.mkv"))


def test_filesystem_root_as_a_base_path_allows_nothing_extra(roots, monkeypatch):
    drive_root = os.path.abspath(os.sep)
    monkeypatch.setattr(settings, "allowed_base_paths", [drive_root])
    assert not FileSystemManager().validate_path_security(str(roots["outside"] / "file.mkv"))


def test_delete_outside_the_roots_leaves_the_file(roots):
    victim = roots["outside"] / "keep.mkv"
    victim.write_bytes(b"x")
    try:
        FileSystemManager().delete_file(str(victim), False)
    except Exception:  # pylint: disable=broad-except
        pass
    assert victim.exists()


# ---------------------------------------------------------------------------
# Sign-in on the file-touching routers
# ---------------------------------------------------------------------------

PROTECTED_PREFIXES = (
    "/api/files",
    "/api/ingress",
    "/api/library/",
    "/api/metadata/",
    "/api/tape-ingest",
    "/api/settings",
)


def _requires_sign_in(route: APIRoute) -> bool:
    return any(dep.call is require_any_auth for dep in route.dependant.dependencies)


def test_every_route_on_the_file_routers_requires_sign_in():
    from main import app

    routes = [
        route for route in app.routes
        if isinstance(route, APIRoute) and route.path.startswith(PROTECTED_PREFIXES)
    ]
    assert len(routes) > 50, "expected the file, ingress, library, metadata and tape routes"
    unprotected = sorted(f"{sorted(r.methods)} {r.path}" for r in routes if not _requires_sign_in(r))
    assert unprotected == []


@pytest.mark.asyncio
@pytest.mark.parametrize("method,path", [
    ("POST", "/api/files/delete"),
    ("POST", "/api/files/move"),
    ("PUT", "/api/ingress/config"),
    ("GET", "/api/ingress/queue/items"),
    ("GET", "/api/tape-ingest/scan-roots"),
])
async def test_file_endpoints_answer_401_without_credentials(method, path):
    from main import app
    from db.database import get_db

    session = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    session.execute = AsyncMock(return_value=result)

    async def _fake_db():
        yield session

    app.dependency_overrides[get_db] = _fake_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.request(method, path, json={})
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert response.status_code == 401


# ---------------------------------------------------------------------------
# Tape image names
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("original,expected", [
    ("cover.jpg", "cover.jpg"),
    ("Tape 01 front.jpg", "Tape 01 front.jpg"),
    ("../../etc/cron.d/evil.jpg", "evil.jpg"),
    ("..\\..\\Windows\\evil.jpg", "evil.jpg"),
    ("/abs/path/photo.jpg", "photo.jpg"),
    ("C:\\Users\\me\\photo.jpg", "photo.jpg"),
    ("a/b:c*d.jpg", "b_c_d.jpg"),
])
def test_upload_name_keeps_only_a_safe_file_name(original, expected):
    assert tape_ingest._safe_upload_name(original, ".jpg") == expected


@pytest.mark.parametrize("original", [None, "", "___.jpg", "dir/"])
def test_upload_name_falls_back_to_a_generated_name(original):
    name = tape_ingest._safe_upload_name(original, ".jpg")
    assert name.startswith("image_") and name.endswith(".jpg")
    assert os.path.basename(name) == name


@pytest.mark.parametrize("original",["..jpg", "/.jpg", "..", "a/../..", "....//....//x.jpg"])
def test_upload_name_is_always_a_bare_file_name(original):
    name = tape_ingest._safe_upload_name(original, ".jpg")
    assert os.path.basename(name) == name and name.endswith(".jpg")
    assert ".." not in name
    tape_ingest._check_image_name(name)


@pytest.mark.parametrize("tape_id", ["..", ".", "a/b", "a\\b", "", "tape 1"])
def test_tape_id_with_path_characters_is_rejected(tape_id):
    with pytest.raises(HTTPException) as caught:
        tape_ingest._check_tape_id(tape_id)
    assert caught.value.status_code == 400


@pytest.mark.parametrize("filename", ["..", ".", "a/b.jpg", "a\\b.jpg", ""])
def test_image_name_with_path_characters_is_rejected(filename):
    with pytest.raises(HTTPException) as caught:
        tape_ingest._check_image_name(filename)
    assert caught.value.status_code == 400
