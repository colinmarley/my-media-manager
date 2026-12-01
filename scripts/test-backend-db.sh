#!/usr/bin/env bash
# Run the backend test suite with the Postgres-backed tests switched on:
# start a throwaway postgres:16 container, point TEST_DATABASE_URL at it, run
# pytest, and remove the container afterwards (also on failure or Ctrl-C).
#
#   scripts/test-backend-db.sh                       # the whole backend suite
#   scripts/test-backend-db.sh tests/test_loans.py   # just these tests
#
# PYTHON picks the interpreter (default: python3, else python); TEST_PG_PORT
# the loopback port the container listens on (default: 5439). The database is
# named mmm_test: the tests refuse any database without "test" in its name.
set -euo pipefail

if [ -z "${PYTHON:-}" ]; then
  if command -v python3 >/dev/null 2>&1; then PYTHON=python3; else PYTHON=python; fi
fi
PORT="${TEST_PG_PORT:-${RELEASES_TEST_DB_PORT:-5439}}"
NAME="mmm-backend-test-pg-$$"
DB="mmm_test"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

cleanup() { docker rm -f "$NAME" >/dev/null 2>&1 || true; }
trap cleanup EXIT

docker run -d --name "$NAME" -p "127.0.0.1:${PORT}:5432" \
  -e POSTGRES_PASSWORD=t -e POSTGRES_DB="$DB" postgres:16 >/dev/null

ready=""
for _ in $(seq 1 60); do
  # Ready twice in a row: the image restarts Postgres once during first start.
  if docker exec "$NAME" pg_isready -U postgres -d "$DB" >/dev/null 2>&1; then
    sleep 1
    if docker exec "$NAME" pg_isready -U postgres -d "$DB" >/dev/null 2>&1; then
      ready=1
      break
    fi
  fi
  sleep 1
done
if [ -z "$ready" ]; then
  echo "Postgres in $NAME did not become ready." >&2
  exit 1
fi

cd "$ROOT/backend"
if [ "$#" -eq 0 ]; then
  set -- tests/
fi
TEST_DATABASE_URL="postgresql+asyncpg://postgres:t@127.0.0.1:${PORT}/${DB}" \
  "$PYTHON" -m pytest -q -p no:cacheprovider "$@"
