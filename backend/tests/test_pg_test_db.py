"""The single TEST_DATABASE_URL switch (tests/pg_test_db.py) and its safety check."""

import pytest

from tests.pg_test_db import UnsafeTestDatabase, check_is_test_database, resolve_test_database_url

URL = "postgresql+asyncpg://postgres:t@127.0.0.1:5439/{}"


def test_unset_means_skip():
    assert resolve_test_database_url({}) is None
    assert resolve_test_database_url({"TEST_DATABASE_URL": "  "}) is None


def test_standard_name_wins_over_the_old_ones():
    env = {"TEST_DATABASE_URL": URL.format("a_test"), "CATALOG_TEST_DATABASE_URL": URL.format("b_test")}
    assert resolve_test_database_url(env) == URL.format("a_test")


@pytest.mark.parametrize("name", [
    "CATALOG_TEST_DATABASE_URL", "INGRESS_TRIAGE_TEST_DATABASE_URL", "STORAGE_LOCATIONS_TEST_DATABASE_URL",
])
def test_old_names_still_work(name):
    assert resolve_test_database_url({name: URL.format("mmm_test")}) == URL.format("mmm_test")


@pytest.mark.parametrize("database", ["postgres", "media_manager", "", "prod"])
def test_a_database_without_test_in_its_name_is_refused(database):
    with pytest.raises(UnsafeTestDatabase):
        check_is_test_database(URL.format(database))
    with pytest.raises(UnsafeTestDatabase):
        resolve_test_database_url({"INGRESS_TRIAGE_TEST_DATABASE_URL": URL.format(database)})


@pytest.mark.parametrize("database", ["mmm_test", "media_manager_test", "TEST", "test_db"])
def test_test_databases_are_accepted(database):
    assert check_is_test_database(URL.format(database)) == URL.format(database)


def test_garbage_is_refused():
    with pytest.raises(UnsafeTestDatabase):
        check_is_test_database("not a url")
