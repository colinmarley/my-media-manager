"""GET /api/ingress/queue/status-map?filePath=...: answer only the files asked about.

The rip results page follows a job's few output files; without the filter it downloaded the
status of the whole queue on every refresh. Without ``filePath`` the map is unchanged.
"""

from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient


def _item(item_id, path, status):
    return {"id": item_id, "file_path": path, "status": status, "confidence_score": 90,
            "best_match": {"title": "Alien"}}


ITEMS = [
    _item("q1", "/rips/Alien (1979)/Alien (1979).mkv", "pending"),
    _item("q2", "/rips/Alien (1979)/Alien (1979)-trailer.mkv", "completed"),
    _item("q3", "/ingest/Other.mkv", "needs_review"),
]


@pytest.fixture()
def app():
    from api.mobile_auth import require_any_auth
    from main import app as fastapi_app

    previous = getattr(fastapi_app.state, "ingress_queue_service", None)
    fastapi_app.dependency_overrides[require_any_auth] = lambda: None
    fastapi_app.state.ingress_queue_service = SimpleNamespace(get_queue_items=lambda status=None: list(ITEMS))
    try:
        yield fastapi_app
    finally:
        fastapi_app.dependency_overrides.pop(require_any_auth, None)
        fastapi_app.state.ingress_queue_service = previous


async def _get(app, params):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return await client.get("/api/ingress/queue/status-map", params=params)


@pytest.mark.asyncio
async def test_without_a_filter_every_item_is_answered(app):
    response = await _get(app, None)
    assert response.status_code == 200
    assert set(response.json()["data"]) == {item["file_path"] for item in ITEMS}


@pytest.mark.asyncio
async def test_file_path_filter_answers_only_those_files(app):
    wanted = [ITEMS[0]["file_path"], ITEMS[1]["file_path"], "/rips/not-queued.mkv"]
    response = await _get(app, [("filePath", path) for path in wanted])

    assert response.status_code == 200
    data = response.json()["data"]
    assert set(data) == {ITEMS[0]["file_path"], ITEMS[1]["file_path"]}
    assert data[ITEMS[0]["file_path"]] == {
        "status": "pending", "confidence": 90, "title": "Alien", "queue_item_id": "q1",
    }
    assert data[ITEMS[1]["file_path"]]["status"] == "completed"
