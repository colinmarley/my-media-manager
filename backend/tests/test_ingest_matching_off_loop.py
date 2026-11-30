"""Matching and probing never block the event loop (D7).

A ticker coroutine runs next to a deliberately slow match: every blocking step (MediaInfo probe,
the OMDb/TMDB matcher, the metadata enrichment, folder scans) sleeps with ``time.sleep``. On the
event loop each sleep would stall the ticker for its whole length; in a worker thread the
ticker keeps going.
"""

import asyncio
import os
import time

import pytest
from httpx import ASGITransport, AsyncClient

from services.assignment_orchestrator import AssignmentOrchestrator
from services.ingress_queue_service import QUEUE_AUTO_ASSIGNED, QUEUE_NEEDS_REVIEW, IngressQueueService

SLOW = 0.4
TICK = 0.01
BEST = {"source": "manual", "title": "Some Movie", "year": 2010, "media_type": "movie",
        "confidence_score": 95, "media_id": "123", "imdb_id": "tt0000123"}


class _SlowMatcher:
    def __init__(self, best=BEST):
        self.best = best

    def search_and_match(self, parsed_info):
        time.sleep(SLOW)  # a blocking HTTP round trip
        return {"status": "success", "found": True, "candidates": [dict(self.best)], "best_match": dict(self.best),
                "ambiguous": False, "margin": None}


class _Ticker:
    """Counts ticks and records the longest gap between two of them."""

    def __init__(self):
        self.longest_gap = 0.0
        self.ticks = 0
        self._stop = False

    async def run(self):
        last = time.perf_counter()
        while not self._stop:
            await asyncio.sleep(TICK)
            now = time.perf_counter()
            self.longest_gap = max(self.longest_gap, now - last)
            self.ticks += 1
            last = now

    async def around(self, work):
        task = asyncio.create_task(self.run())
        await asyncio.sleep(0)
        try:
            return await work
        finally:
            self._stop = True
            await task


def _source_file(tmp_path, name="Some Movie (2010).mkv"):
    path = tmp_path / "ingest" / "Some Movie (2010)" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    return os.fspath(path)


def _slow(value=None):
    def blocking(*args, **kwargs):
        time.sleep(SLOW)
        return value
    return blocking


@pytest.mark.asyncio
async def test_a_slow_match_and_probe_do_not_stall_the_loop(tmp_path, monkeypatch):
    monkeypatch.setattr("services.ingress_queue_service._get_file_duration", _slow(5_400_000))
    monkeypatch.setattr(IngressQueueService, "_infer_source_media_type", staticmethod(_slow(None)))
    service = IngressQueueService(auto_matcher_service=_SlowMatcher(), auto_assign_threshold=80)
    service.add_manual_file(_source_file(tmp_path))
    ticker = _Ticker()

    processed = await ticker.around(service.process_next_item())

    # Same decision as before the change: matched above the threshold, no orchestrator, so auto_assigned.
    assert processed.status == QUEUE_AUTO_ASSIGNED
    assert processed.media_duration_ms == 5_400_000
    assert processed.best_match["title"] == "Some Movie"
    assert ticker.longest_gap < SLOW / 2, f"the loop stalled for {ticker.longest_gap:.2f}s"
    assert ticker.ticks >= 3 * SLOW / TICK / 2


@pytest.mark.asyncio
async def test_a_low_confidence_match_still_goes_to_review(tmp_path, monkeypatch):
    monkeypatch.setattr("services.ingress_queue_service._get_file_duration", lambda path: None)
    service = IngressQueueService(auto_matcher_service=_SlowMatcher({**BEST, "confidence_score": 40}),
                                  auto_assign_threshold=80)
    service.add_manual_file(_source_file(tmp_path))

    processed = await _Ticker().around(service.process_next_item())

    assert processed.status == QUEUE_NEEDS_REVIEW
    assert processed.parsed_info["review_reason"] == "confidence 40 below threshold 80"


@pytest.mark.asyncio
async def test_filing_probes_and_enrichment_do_not_stall_the_loop(tmp_path, monkeypatch):
    from services import assignment_orchestrator as orchestrator_module

    monkeypatch.setattr("services.ingress_queue_service._get_file_duration", lambda path: None)
    monkeypatch.setattr(IngressQueueService, "_prime_organization_hints_for_item", _slow(None))
    monkeypatch.setattr(IngressQueueService, "_repair_missing_source_path", _slow(None))
    monkeypatch.setattr(IngressQueueService, "_finalize_source_folder_sync", _slow(None))
    monkeypatch.setattr(orchestrator_module.metadata_enrichment_service, "enrich_payload", _slow({}))

    class _Organizer:
        async def organize_assignment(self, assignment, media):
            return {"success": True, "operations": [], "targetPath": "/library/Movies/Some Movie (2010)"}

    service = IngressQueueService(
        auto_matcher_service=_SlowMatcher(),
        assignment_orchestrator=AssignmentOrchestrator(file_organization_service=_Organizer()),
        auto_assign_threshold=80,
    )
    service.add_manual_file(_source_file(tmp_path))
    ticker = _Ticker()

    processed = await ticker.around(service.process_next_item())

    assert processed.status == "completed"
    assert ticker.longest_gap < SLOW / 2, f"the loop stalled for {ticker.longest_gap:.2f}s"


@pytest.mark.asyncio
async def test_manual_assign_route_enrichment_does_not_stall_the_loop(monkeypatch):
    from api import ingress_operations
    from api.mobile_auth import require_any_auth
    from main import app

    monkeypatch.setattr(ingress_operations.metadata_enrichment_service, "enrich_payload", _slow({}))

    class _Queue:
        async def manual_assign_item(self, item_id, match_payload, organize_now=False, manual_action=False):
            return None  # 404 after the enrichment: only the enrichment is under test

    async def _signed_in():
        return object()

    saved = getattr(app.state, "ingress_queue_service", None)
    app.state.ingress_queue_service = _Queue()
    app.dependency_overrides[require_any_auth] = _signed_in
    ticker = _Ticker()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await ticker.around(client.post(
                "/api/ingress/queue/manual-assign",
                json={"itemId": "item-1", "title": "Some Movie", "mediaType": "movie", "source": "manual"},
            ))
    finally:
        app.state.ingress_queue_service = saved
        app.dependency_overrides.pop(require_any_auth, None)

    assert resp.status_code == 404
    assert ticker.longest_gap < SLOW / 2, f"the loop stalled for {ticker.longest_gap:.2f}s"
