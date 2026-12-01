"""
Global pytest configuration for the backend test suite.

This file is executed by pytest before any test module is imported.
It sets environment variables that point the application settings at the
isolated TEST database, so the test suite can NEVER connect to the
production database — even by accident.

Unit tests (the current suite) mock get_db entirely, so no real database
connection is made at all.  Integration tests (marked with @pytest.mark.integration)
use the test database started by `make test-integration` / docker-compose.test.yml.
"""

import os

# ---------------------------------------------------------------------------
# Guard: redirect the database URL to the test database BEFORE any app
# module is loaded.  pydantic-settings gives env vars higher priority than
# .env files, so this always wins.
# ---------------------------------------------------------------------------

# Port matches docker-compose.test.yml (TEST_DB_PORT, default 55433).
_TEST_DB_PORT = os.environ.get("TEST_DB_PORT", "55433")
os.environ.setdefault(
    "DATABASE_URL",
    f"postgresql+asyncpg://media_user:test_password@localhost:{_TEST_DB_PORT}/media_manager_test",
)



# ---------------------------------------------------------------------------
# Sign-in for the route tests of the file-touching routers.
#
# Every route under /api/ingress, /api/files, /api/library, /api/metadata,
# /api/tape-ingest and /api/settings requires a signed-in caller (see SIGNED_IN
# in main.py). The modules below test what those routes do, not who may call
# them, so they run as a signed-in caller. That the routes refuse anonymous
# callers is covered by test_file_endpoint_safety.py, which is not listed here.
# ---------------------------------------------------------------------------

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh_sign_in_limits():
    """Wrong-passphrase counts are process-wide; each test starts with none."""
    from api.auth import get_login_throttle

    get_login_throttle().reset()
    yield
    get_login_throttle().reset()

_SIGNED_IN_MODULES = {
    "test_activity",
    "test_catalog_list_paging",
    "test_catalog_stats",
    "test_catalog_stats_qa_probes",
    "test_catalog_stats_qa_probes_round2",
    "test_content_verifier",
    "test_extras_held_for_review",
    "test_file_browser_inventory",
    "test_ingest_operations",
    "test_ingress_queue_triage_api",
    "test_ingress_reset",
    "test_ingress_triage_ai_api_issue36",
    "test_ingress_triage_qa_probes_issue34",
    "test_ingress_triage_qa_probes_round3_issue34",
    "test_ingress_triage_qa_probes_round4_issue34",
    "test_ingress_triage_qa_probes_round5_issue34",
    "test_ingress_triage_review_fixes_issue34",
    "test_startup_bootstrap",
}


@pytest.fixture(autouse=True)
def _signed_in_for_file_route_tests(request):
    if request.module.__name__.rsplit(".", 1)[-1] not in _SIGNED_IN_MODULES:
        yield
        return
    from api.mobile_auth import require_any_auth
    from main import app

    async def _signed_in():
        return object()

    app.dependency_overrides[require_any_auth] = _signed_in
    try:
        yield
    finally:
        app.dependency_overrides.pop(require_any_auth, None)
