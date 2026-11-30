"""Settings > Status and Export, the auto-processor switch, and merge writes to a missing record.

No database needed: the routes run with the sign-in and the session overridden.
"""

import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from services import connection_checks, job_status as job_status_module
from services.job_status import JobStatusRegistry, count_summary, redact


# ---------------------------------------------------------------------------
# job status
# ---------------------------------------------------------------------------


def _clock():
    return datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)


def test_track_records_a_run_and_a_failure():
    registry = JobStatusRegistry(clock=_clock)
    registry.define("j", "Job", "Does things")
    with registry.track("j") as run:
        run.summary = "3 done"
    ok = registry.get("j")
    assert ok["result"] == "ok" and ok["summary"] == "3 done" and ok["running"] is False
    assert ok["lastStartedAt"] == ok["lastFinishedAt"] == _clock().isoformat()

    with pytest.raises(RuntimeError):
        with registry.track("j"):
            raise RuntimeError("could not reach postgresql://user:hunter2@db/x?api_key=abc123")
    failed = registry.get("j")
    assert failed["result"] == "failed" and failed["failures"] == 1 and failed["runs"] == 2
    assert "hunter2" not in failed["lastError"] and "abc123" not in failed["lastError"]
    assert failed["summary"] == "3 done"  # the last good summary is kept


def test_cancel_only_clears_running():
    registry = JobStatusRegistry(clock=_clock)
    with pytest.raises(asyncio.CancelledError):
        with registry.track("j"):
            raise asyncio.CancelledError()
    assert registry.get("j")["running"] is False and registry.get("j")["result"] is None


def test_define_keeps_state_set_later():
    registry = JobStatusRegistry(clock=_clock)
    registry.define("j", "Job", "")
    registry.set_state("j", enabled=False, note="Off on the server")
    registry.define("j", "Job", "")
    assert registry.get("j")["enabled"] is False and registry.get("j")["note"] == "Off on the server"


def test_redact_and_count_summary():
    assert redact("Bearer abc.def token=xyz https://u:p@host/") == "Bearer *** token=*** https://***@host/"
    assert count_summary({"a": 2, "b": 0}, {"a": "gone", "b": "back"}) == "2 gone"
    assert count_summary({}, {"a": "gone"}, empty="none") == "none"


def test_retention_summary_keeps_counted_rows_apart():
    from services.retention_service import retention_summary

    counts = {"sessions": 2, "ingress_queue_gone": 5, "mobile_tokens": 0}
    assert retention_summary(counts, closed_queue_enabled=False) == (
        "Deleted: 2 sessions; counted only (closed-item clean-up is off): 5 ingress queue gone"
    )
    assert retention_summary({"sessions": 0}) == "Nothing to delete"
    assert retention_summary(counts, dry_run=True).startswith("Dry run, would delete: 2 sessions")


# ---------------------------------------------------------------------------
# "Match new files automatically"
# ---------------------------------------------------------------------------


class _Watcher:
    is_running = True


class _RunningTask:
    def done(self):
        return False


def test_processing_state_follows_the_saved_switch():
    from api.ingress_operations import PROCESSING_OFF, apply_runtime_config, processing_state

    state = SimpleNamespace(
        file_watcher_service=_Watcher(), _watcher_should_run=True, ingress_auto_processor_task=_RunningTask(),
        ingress_runtime_config={"autoProcessEnabled": True}, ingress_queue_service=None,
        auto_matcher_service=None, assignment_orchestrator=None,
    )
    assert processing_state(state)["active"] is True
    apply_runtime_config(state, {"autoProcessEnabled": False})
    assert processing_state(state) == {"active": False, "reason": PROCESSING_OFF}
    apply_runtime_config(state, {"autoProcessEnabled": True})
    assert processing_state(state)["active"] is True


def test_the_switch_is_kept_when_saved_and_loaded_again():
    """PUT /config stores it through normalize_config_overrides; startup loads the same dict."""
    from api.ingress_operations import auto_process_enabled, normalize_config_overrides

    saved = normalize_config_overrides({"autoProcessEnabled": False, "unknown": 1})
    assert saved == {"autoProcessEnabled": False}
    restarted = SimpleNamespace(ingress_runtime_config={"autoProcessEnabled": True, **saved})
    assert auto_process_enabled(restarted) is False


def test_auto_organize_reaches_the_orchestrator():
    from api.ingress_operations import apply_runtime_config

    orchestrator = SimpleNamespace(auto_organize_enabled=True)
    state = SimpleNamespace(ingress_runtime_config={}, ingress_queue_service=None, auto_matcher_service=None,
                            assignment_orchestrator=orchestrator)
    apply_runtime_config(state, {"autoOrganizeEnabled": False})
    assert orchestrator.auto_organize_enabled is False


@pytest.mark.asyncio
async def test_the_running_processor_honours_a_change_without_a_restart(monkeypatch):
    import main

    calls = []

    class _Queue:
        def get_retry_candidate_ids(self, now=None):
            return []

        async def flush_unsaved_items(self):
            return 0

        async def process_next_item(self):
            calls.append(1)
            return None

    runtime = {"autoProcessEnabled": True}
    app = SimpleNamespace(state=SimpleNamespace(
        file_watcher_service=_Watcher(), ingress_queue_service=_Queue(), _watcher_should_run=True,
        ingress_runtime_config=runtime,
    ))
    sleeps = {"n": 0}

    async def fake_sleep(seconds):
        sleeps["n"] += 1
        if sleeps["n"] == 2:
            runtime["autoProcessEnabled"] = False  # switched off in Settings while running
            calls.clear()
        if sleeps["n"] >= 5:
            raise asyncio.CancelledError()

    monkeypatch.setattr(main.asyncio, "sleep", fake_sleep)
    with pytest.raises(asyncio.CancelledError):
        await main.run_ingress_auto_processor(app)
    assert calls == []  # nothing matched after the switch went off
    assert "Matching is off" in job_status_module.job_status.get("inbox_auto_processor")["note"]


def test_lifespan_always_starts_the_processor():
    import inspect

    import main

    source = inspect.getsource(main.lifespan)
    assert "if settings.ingress_auto_process_enabled:" not in source
    assert "run_ingress_auto_processor(app)" in source


# ---------------------------------------------------------------------------
# connections
# ---------------------------------------------------------------------------


class _Session:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def execute(self, _stmt):
        return None


def _configure(monkeypatch, **values):
    for key, value in values.items():
        monkeypatch.setattr(connection_checks.settings, key, value)


@pytest.mark.asyncio
async def test_connections_report_each_state_and_never_the_keys(monkeypatch, tmp_path):
    ingest = tmp_path / "ingest"
    ingest.mkdir()
    _configure(
        monkeypatch,
        disc_ripper_url="http://ripper.test", omdb_api_key="OMDBSECRET", tmdb_api_key="TMDBSECRET",
        localai_url="http://vision.test", localai_api_key="VISIONSECRET", localai_vision_model="m1",
        ingest_ai_base_url="https://api.typesafe.ai/v1", ingest_ai_api_key="",
    )
    monkeypatch.setattr(connection_checks.storage_paths, "ingest_roots", lambda: [str(ingest)])
    monkeypatch.setattr(connection_checks.storage_paths, "library_root", lambda: str(tmp_path / "missing"))

    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host == "ripper.test":
            raise httpx.ConnectError("boom http://ripper.test/health", request=request)
        if host == "www.omdbapi.com":
            return httpx.Response(401, json={"Response": "False", "Error": "Invalid API key!"})
        if host == "api.themoviedb.org":
            return httpx.Response(200, json={})
        if host == "vision.test":
            assert request.headers["authorization"] == "Bearer VISIONSECRET"
            return httpx.Response(200, json={"data": [{"id": "m1"}]})
        return httpx.Response(500)

    result = await connection_checks.ConnectionMonitor(clock=_clock).run(
        transport=httpx.MockTransport(handler), session_factory=_Session,
    )
    by_id = {c["id"]: c for c in result["connections"]}
    assert by_id["database"]["status"] == "ok"
    assert by_id["disc_ripper"]["status"] == "unreachable"
    assert by_id["disc_ripper"]["error"].startswith("Could not connect")
    assert by_id["omdb"]["status"] == "unreachable" and "Invalid API key" in by_id["omdb"]["error"]
    assert by_id["tmdb"]["status"] == "ok"
    assert by_id["vision_model"]["status"] == "ok"
    assert by_id["decision_model"]["status"] == "not_configured"
    assert by_id["ingest_folders"]["status"] == "ok"
    assert by_id["library_folder"]["status"] == "unreachable"
    assert by_id["disc_ripper"]["lastErrorAt"] == _clock().isoformat()
    dumped = json.dumps(result)
    for secret in ("OMDBSECRET", "TMDBSECRET", "VISIONSECRET", "ripper.test", "vision.test"):
        assert secret not in dumped


@pytest.mark.asyncio
async def test_missing_keys_are_not_set_up_and_a_slow_service_times_out(monkeypatch):
    _configure(monkeypatch, omdb_api_key="", tmdb_api_key="", disc_ripper_url="http://ripper.test")

    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        assert (await connection_checks.check_omdb(client)).status == "not_configured"
        assert (await connection_checks.check_tmdb(client)).status == "not_configured"
        slow = await connection_checks.check_disc_ripper(client)
    assert slow.status == "unreachable" and slow.error.startswith("No answer within")


def test_http_error_words_never_repeat_the_url():
    request = httpx.Request("GET", "https://api.example.test/x?api_key=SECRET")
    error = httpx.HTTPStatusError("bad https://api.example.test/x?api_key=SECRET", request=request,
                                  response=httpx.Response(401, request=request))
    assert connection_checks.http_error_words(error) == "The key was refused (error 401)."


# ---------------------------------------------------------------------------
# routes
# ---------------------------------------------------------------------------


@pytest.fixture()
def signed_in_app():
    from api.mobile_auth import require_any_auth
    from main import app

    async def _signed_in():
        return object()

    app.dependency_overrides[require_any_auth] = _signed_in
    yield app
    app.dependency_overrides.clear()


def test_new_routes_need_sign_in():
    from api import export, system_status
    from api.mobile_auth import require_any_auth

    for router in (export.router, system_status.router):
        assert any(dep.dependency is require_any_auth for dep in router.dependencies)


@pytest.mark.asyncio
async def test_jobs_route_lists_every_job(signed_in_app, monkeypatch):
    from services import episode_sync

    monkeypatch.setattr(episode_sync, "tmdb_configured", lambda: False)
    saved = getattr(signed_in_app.state, "library_inventory_service", None)
    signed_in_app.state.library_inventory_service = SimpleNamespace(status=lambda: {
        "running": False, "phase": "failed", "startedAt": "2026-01-01T00:00:00+00:00",
        "finishedAt": "2026-01-01T00:01:00+00:00", "lastError": "share not mounted", "counts": {"newFiles": 2},
    })
    try:
        async with AsyncClient(transport=ASGITransport(app=signed_in_app), base_url="http://test") as client:
            jobs = (await client.get("/api/system/jobs")).json()["jobs"]
    finally:
        signed_in_app.state.library_inventory_service = saved
    ids = [job["id"] for job in jobs]
    for expected in ("inbox_auto_processor", "missing_files", "retention", "content_verify",
                     "proposal_refresh", "inventory", "episode_fetch"):
        assert expected in ids
    inventory = next(job for job in jobs if job["id"] == "inventory")
    assert inventory["result"] == "failed" and inventory["lastError"] == "share not mounted"
    assert inventory["summary"] == "2 new"


def test_health_stays_public_and_cheap():
    import inspect

    import main

    route = next(r for r in main.app.routes if getattr(r, "path", None) == "/health")
    assert not route.dependencies
    source = inspect.getsource(main.health_check)
    assert "connection_checks" not in source and "job_status" not in source


# ---------------------------------------------------------------------------
# export
# ---------------------------------------------------------------------------


def test_csv_cells_are_formula_safe_and_the_file_has_a_bom():
    from services.catalog_export import safe_cell, to_csv

    assert safe_cell("=HYPERLINK(1)") == "'=HYPERLINK(1)"
    for start in ("+1", "-1", "@x", "\tx"):
        assert safe_cell(start).startswith("'")
    assert safe_cell(["Drama", "Crime"]) == "Drama, Crime"
    assert safe_cell(None) == "" and safe_cell(True) == "Yes"
    text = to_csv(["Title"], [["Amélie"], ["=1+1"]])
    assert text.startswith("﻿Title\r\n")
    assert "Amélie" in text and "'=1+1" in text


def test_rows_have_one_cell_per_column():
    from services import catalog_export as ce

    created = datetime(2026, 1, 1, tzinfo=timezone.utc)
    movie = SimpleNamespace(title="Alien", release_date="25 May 1979", genres=["Horror"], content_rating="R",
                            runtime="117 min", imdb_id="tt0078748", tmdb_id="348", imdb_rating="8.5", notes=None,
                            created_at=created)
    series = SimpleNamespace(title="Firefly", running_years=["2002", "2003"], genres=[], content_rating=None,
                             total_seasons=1, imdb_id=None, tmdb_id=None, imdb_rating=None, notes=None,
                             created_at=created)
    disc = SimpleNamespace(title="Alien", format="BLURAY", disc_number=1, edition=None, barcode="0123",
                           region_code="A", condition="Good", storage_type="Box", storage_id="MED0001",
                           purchase_date=None, created_at=created)
    assert ce.movie_row(movie)[2] == "1979"
    assert ce.series_row(series)[2] == "2002–2003"
    row = ce.disc_row(disc, "Alien Anthology", ["Alien"], "Sam")
    assert row[2] == "Blu-ray" and row[10] == "Box MED0001" and row[11] == "Sam"
    for built, columns in ((ce.movie_row(movie), ce.TITLE_COLUMNS), (row, ce.MEDIA_COLUMNS)):
        assert len(built) == len(columns)


@pytest.mark.asyncio
async def test_export_routes_send_a_csv_download(signed_in_app, monkeypatch):
    from db.database import get_db
    from services import catalog_export

    async def _db():
        yield MagicMock()

    monkeypatch.setattr(catalog_export, "titles_csv", AsyncMock(return_value="﻿Type,Title\r\n"))
    monkeypatch.setattr(catalog_export, "media_csv", AsyncMock(return_value="﻿Kind,Title\r\n"))
    signed_in_app.dependency_overrides[get_db] = _db
    async with AsyncClient(transport=ASGITransport(app=signed_in_app), base_url="http://test") as client:
        titles = await client.get("/api/export/titles.csv")
        media = await client.get("/api/export/media.csv")
    assert titles.status_code == media.status_code == 200
    assert titles.headers["content-type"].startswith("text/csv")
    assert 'filename="titles-' in titles.headers["content-disposition"]
    assert titles.content.startswith("﻿".encode("utf-8"))
    assert 'filename="discs-and-tapes-' in media.headers["content-disposition"]


# ---------------------------------------------------------------------------
# merge write to a record that is gone
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["discs", "tapes"])
async def test_merge_to_a_missing_record_is_404_and_creates_nothing(signed_in_app, kind):
    from db.database import get_db

    db = MagicMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    db.execute = AsyncMock(return_value=result)
    db.commit = AsyncMock()
    db.flush = AsyncMock()

    async def _db():
        yield db

    signed_in_app.dependency_overrides[get_db] = _db
    async with AsyncClient(transport=ASGITransport(app=signed_in_app), base_url="http://test") as client:
        response = await client.put(f"/api/catalog/{kind}/gone-1?merge=true", json={"condition": "Good"})
    assert response.status_code == 404
    assert "no longer in the catalog" in response.json()["detail"]
    db.add.assert_not_called()
    db.commit.assert_not_awaited()
