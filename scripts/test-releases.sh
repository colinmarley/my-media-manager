#!/usr/bin/env bash
# The database-backed catalog and release tests on a throwaway Postgres 16
# container. A shortcut for scripts/test-backend-db.sh with these files;
# pass paths to run others (tests/ for the whole suite).
#
#   scripts/test-releases.sh
#   scripts/test-releases.sh tests/
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ "$#" -eq 0 ]; then
  set -- tests/test_releases.py tests/test_release_client_flows.py tests/test_release_coverage.py \
    tests/test_release_coverage_api.py tests/test_physical_releases_migration.py tests/test_catalog_errors.py \
    tests/test_catalog_list_paging.py
fi
exec bash "$DIR/test-backend-db.sh" "$@"
