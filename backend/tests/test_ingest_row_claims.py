"""Manual queue actions and the auto-processor never work on the same row at once (D5).

Every test interleaves two actions on purpose: the first is held inside the organizer (an
asyncio.Event it waits on) while the second is started on the same queue item. The second must
get QueueItemBusy (409 over HTTP) and the organizer must run exactly once.
"""

import asyncio
import os

import pytest
from httpx import ASGITransport, AsyncClient

from services.ingress_queue_service import (
    QUEUE_COMPLETED,
    QUEUE_FAILED,
    QUEUE_NEEDS_REVIEW,
    QUEUE_PENDING,
    IngressQueueService,
    QueueItemBusy,
)

BEST = {"source": "manual", "title": "Some Movie", "year": 2010, "media_type": "movie",
        "confidence_score": 95, "media_id": "123", "imdb_id": "tt0000123"}
ASSIGN = {"source": "tmdb", "title": "Some Movie", "year": 2010, "media_type": "movie", "media_id": "123"}


class _GatedOrchestrator:
    """Counts organize calls; the first one waits until the test opens the gate."""

    def __init__(self):
        self.calls = []
        self.entered = asyncio.Event()
        self.gate = asyncio.Event()

    async def auto_assign(self, queue_item, force_organize=False):
        self.calls.append(queue_item["id"])
        self.entered.set()
        await self.gate.wait()
        return {"assignment_id": f"a-{len(self.calls)}", "organized": True,
                "organization_result": {"success": True}}


class _StubMatcher:
    def search_and_match(self, parsed_info):
        return {"status": "success", "found": True, "candidates": [BEST], "best_match": dict(BEST),
                "ambiguous": False, "margin": None}


@pytest.fixture()
def signed_in():
    from api.mobile_auth import require_any_auth
    from main import app

    async def _signed_in():
        return object()

    app.dependency_overrides[require_any_auth] = _signed_in
    try:
        yield
    finally:
        app.dependency_overrides.pop(require_any_auth, None)


def _source_file(tmp_path, name="Some Movie (2010).mkv"):
    path = tmp_path / "ingest" / "Some Movie (2010)" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    return os.fspath(path)


def _service(orchestrator):
    return IngressQueueService(auto_matcher_service=_StubMatcher(), assignment_orchestrator=orchestrator,
                               auto_assign_threshold=80)


def _reviewable(service, tmp_path):
    item = service.add_manual_file(_source_file(tmp_path))
    item.status = QUEUE_NEEDS_REVIEW
    item.best_match = dict(BEST)
    item.confidence_score = 95
    return item


async def _while_held(orchestrator, first, second):
    """Start ``first``, wait until it is inside the organizer, run ``second``, then let ``first`` finish."""
    task = asyncio.create_task(first)
    await asyncio.wait_for(orchestrator.entered.wait(), timeout=5)
    try:
        # A second action that reaches the organizer waits on the closed gate: that is the race.
        outcome = await asyncio.wait_for(second, timeout=2)
    except QueueItemBusy as exc:
        outcome = exc
    orchestrator.gate.set()
    return await task, outcome


@pytest.mark.asyncio
async def test_manual_assign_while_the_processor_files_the_same_row_is_refused(tmp_path):
    orchestrator = _GatedOrchestrator()
    service = _service(orchestrator)
    item = service.add_manual_file(_source_file(tmp_path))

    processed, outcome = await _while_held(
        orchestrator,
        service.process_next_item(),
        service.manual_assign_item(item.id, ASSIGN, organize_now=True, manual_action=True),
    )

    assert isinstance(outcome, QueueItemBusy)
    assert orchestrator.calls == [item.id]  # filed once, by the processor
    assert processed.status == QUEUE_COMPLETED
    assert not service.is_claimed(item.id)


@pytest.mark.asyncio
async def test_accept_while_the_processor_files_the_same_row_is_refused(tmp_path):
    """The processor's status is already `auto_assigned` while it organizes: a status check alone let this through."""
    orchestrator = _GatedOrchestrator()
    service = _service(orchestrator)
    item = service.add_manual_file(_source_file(tmp_path))

    _processed, outcome = await _while_held(
        orchestrator, service.process_next_item(), service.mark_complete(item.id, manual_action=True),
    )

    assert isinstance(outcome, QueueItemBusy)
    assert orchestrator.calls == [item.id]


@pytest.mark.asyncio
async def test_a_second_action_during_a_manual_assign_is_refused(tmp_path):
    orchestrator = _GatedOrchestrator()
    service = _service(orchestrator)
    item = _reviewable(service, tmp_path)

    assigned, outcome = await _while_held(
        orchestrator,
        service.manual_assign_item(item.id, ASSIGN, organize_now=True, manual_action=True),
        service.mark_complete(item.id, manual_action=True),
    )

    assert isinstance(outcome, QueueItemBusy)
    assert orchestrator.calls == [item.id]
    assert assigned.status == QUEUE_COMPLETED


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["ignore", "dismiss", "retry", "fail"])
async def test_other_manual_actions_during_a_manual_assign_are_refused(tmp_path, action):
    orchestrator = _GatedOrchestrator()
    service = _service(orchestrator)
    item = _reviewable(service, tmp_path)
    second = {
        "ignore": lambda: service.mark_ignored(item.id),
        "dismiss": lambda: service.dismiss_item(item.id),
        "retry": lambda: service.retry_item(item.id),
        "fail": lambda: service.mark_failed(item.id, "not this one"),
    }[action]()

    assigned, outcome = await _while_held(
        orchestrator,
        service.manual_assign_item(item.id, ASSIGN, organize_now=True, manual_action=True),
        second,
    )

    assert isinstance(outcome, QueueItemBusy)
    assert assigned.status == QUEUE_COMPLETED  # the assign's decision stands


@pytest.mark.asyncio
async def test_retry_of_a_row_the_processor_holds_does_not_queue_it_twice(tmp_path):
    orchestrator = _GatedOrchestrator()
    service = _service(orchestrator)
    item = service.add_manual_file(_source_file(tmp_path))

    async def retry_then_process_again():
        await service.retry_item(item.id)
        return await service.process_next_item()

    _processed, outcome = await _while_held(orchestrator, service.process_next_item(), retry_then_process_again())

    assert isinstance(outcome, QueueItemBusy)
    assert orchestrator.calls == [item.id]


@pytest.mark.asyncio
async def test_the_processor_skips_a_row_a_person_holds(tmp_path):
    orchestrator = _GatedOrchestrator()
    service = _service(orchestrator)
    item = service.add_manual_file(_source_file(tmp_path))  # pending

    with service.lock:
        service.claim_locked(item)
    try:
        assert await service.process_next_item() is None
    finally:
        service.release_claim(item)
    assert item.status == QUEUE_PENDING
    orchestrator.gate.set()
    assert (await service.process_next_item()).status == QUEUE_COMPLETED


@pytest.mark.asyncio
async def test_the_claim_is_released_when_the_action_raises(tmp_path):
    service = _service(None)
    item = _reviewable(service, tmp_path)

    async def boom(*args, **kwargs):
        raise RuntimeError("organizer exploded")

    service._manual_assign_claimed_item = boom
    with pytest.raises(RuntimeError):
        await service.manual_assign_item(item.id, ASSIGN)
    assert not service.is_claimed(item.id)
    assert (await service.mark_failed(item.id, "later")).status == QUEUE_FAILED


@pytest.mark.asyncio
@pytest.mark.parametrize("path, method, body", [
    ("/api/ingress/queue/manual-assign", "manual_assign_item",
     {"itemId": "item-1", "title": "Some Movie", "mediaType": "movie"}),
    ("/api/ingress/queue/retry", "retry_item", {"itemId": "item-1"}),
    ("/api/ingress/queue/mark-failed", "mark_failed", {"itemId": "item-1", "reason": "x"}),
])
async def test_routes_answer_409_for_a_busy_row(path, method, body, signed_in):
    from main import app

    class _Busy:
        pass

    async def busy(item_id, *args, **kwargs):
        raise QueueItemBusy(f"Queue item '{item_id}' is being processed; try again in a moment")

    service = _Busy()
    setattr(service, method, busy)
    saved = getattr(app.state, "ingress_queue_service", None)
    app.state.ingress_queue_service = service
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(path, json=body)
    finally:
        app.state.ingress_queue_service = saved

    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "QUEUE_ITEM_BUSY"


@pytest.mark.asyncio
async def test_undo_of_a_row_a_person_holds_is_refused(tmp_path):
    from services.ingest_operations import IngestUndoService, UndoError

    service = _service(None)
    item = _reviewable(service, tmp_path)
    item.status = QUEUE_COMPLETED

    class _Log:
        async def for_queue_item(self, queue_item_id):
            raise AssertionError("undo must not start")

    with service.lock:
        service.claim_locked(item)
    try:
        with pytest.raises(UndoError) as exc:
            await IngestUndoService(_Log(), None, service).undo_queue_item(item.id)
    finally:
        service.release_claim(item)
    assert exc.value.code == "QUEUE_ITEM_BUSY"
    assert item.status == QUEUE_COMPLETED
