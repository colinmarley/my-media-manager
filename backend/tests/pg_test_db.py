"""
The one switch for the Postgres-backed tests.

Tests that need a real Postgres read their URL from ``TEST_DATABASE_URL``
through ``TEST_DB_URL`` here and are skipped when it is unset. Older
names (``CATALOG_TEST_DATABASE_URL``, ``INGRESS_TRIAGE_TEST_DATABASE_URL``,
``STORAGE_LOCATIONS_TEST_DATABASE_URL``) still work as fallbacks.

These tests drop and create the whole schema, so a URL whose database name
does not contain ``test`` is refused: the module that asked for it fails to
import with an error that says why, instead of wiping a real database.

``make test-db`` (scripts/test-releases.sh) starts a throwaway container,
runs the whole backend suite with the variable set and removes it.
"""

import os

import pytest
from sqlalchemy.engine import make_url

STANDARD_NAME = "TEST_DATABASE_URL"
LEGACY_NAMES = (
    "CATALOG_TEST_DATABASE_URL",
    "INGRESS_TRIAGE_TEST_DATABASE_URL",
    "STORAGE_LOCATIONS_TEST_DATABASE_URL",
)
SKIP_REASON = f"{STANDARD_NAME} not set"


class UnsafeTestDatabase(RuntimeError):
    """The test database URL names a database that is not obviously a test one."""


def check_is_test_database(url: str) -> str:
    """Return ``url`` when its database name contains ``test``, else raise."""
    try:
        database = make_url(url).database or ""
    except Exception as exc:  # noqa: BLE001 - any parse failure is a refusal
        raise UnsafeTestDatabase(f"{STANDARD_NAME} is not a database URL ({exc}).") from None
    if "test" not in database.lower():
        raise UnsafeTestDatabase(
            f"Refusing to run: the Postgres tests drop and create tables, and the database "
            f"{database!r} in {STANDARD_NAME} does not have 'test' in its name. "
            f"Point it at a throwaway database such as .../mmm_test."
        )
    return url


def resolve_test_database_url(environ=None) -> str | None:
    """The Postgres URL for the database-backed tests, or None to skip them."""
    environ = os.environ if environ is None else environ
    for name in (STANDARD_NAME, *LEGACY_NAMES):
        value = (environ.get(name) or "").strip()
        if value:
            return check_is_test_database(value)
    return None


TEST_DB_URL = resolve_test_database_url()
requires_postgres = pytest.mark.skipif(not TEST_DB_URL, reason=SKIP_REASON)
