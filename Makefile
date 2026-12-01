# =============================================================================
# Makefile  —  Developer workflow commands
#
# Three environments, zero accidents:
#
#   make test              Frontend + backend unit tests  (no database needed)
#   make test-db           Whole backend suite with the Postgres tests on
#                          (throwaway postgres:16 container, removed after)
#   make test-integration  Spin up test DB, run all backend tests, tear down
#   make dev-db            Start a local dev database on port 5432
#   make docker-up         Start the full PRODUCTION stack (Docker only)
#
# See docs/guides/TESTING.md for the full workflow guide.
# =============================================================================

.PHONY: test test-backend test-frontend test-db \
        test-db-up test-db-down test-integration test-releases \
        dev-db \
	reset-library-to-ingest \
        docker-up docker-down \
        help

# Path to the Python interpreter inside the backend virtualenv
PYTHON := backend/venv/bin/python

# ── Help ──────────────────────────────────────────────────────────────────────

help:
	@echo ""
	@echo "Usage: make <target>"
	@echo ""
	@echo "  test              Run all unit tests (frontend + backend, no DB required)"
	@echo "  test-frontend     Run frontend (vitest) unit tests only"
	@echo "  test-backend      Run backend (pytest) unit tests only"
	@echo "  test-db           Run the whole backend suite on a throwaway Postgres (TEST_DATABASE_URL)"
	@echo "  test-integration  Start test DB, run backend tests, stop test DB"
	@echo "  test-releases     Run the release/catalog tests on a throwaway Postgres"
	@echo "  test-db-up        Start the isolated test database container"
	@echo "  test-db-down      Stop and wipe the test database container"
	@echo ""
	@echo "  dev-db            Start a local development database on port 5432"
	@echo "  reset-library-to-ingest  Move Jellyfin Movies/TV Shows back to ingest and wipe library catalog"
	@echo ""
	@echo "  docker-up         Start the production stack (Docker)"
	@echo "  docker-down       Stop the production stack"
	@echo ""

# ── Unit Tests (no real database needed) ─────────────────────────────────────

test-frontend:
	npx vitest run

test-backend:
	cd backend && $(CURDIR)/$(PYTHON) -m pytest tests/ -v

test: test-frontend test-backend

# ── Integration Tests (require the test database) ─────────────────────────────

test-db-up:
	docker compose -f docker-compose.test.yml up -d --wait
	@echo "Test database is ready on 127.0.0.1:$${TEST_DB_PORT:-55433} (override with TEST_DB_PORT)."

test-db-down:
	docker compose -f docker-compose.test.yml down -v
	@echo "Test database stopped and wiped."

test-integration: test-db-up
	cd backend && TEST_DATABASE_URL=postgresql+asyncpg://media_user:test_password@127.0.0.1:$${TEST_DB_PORT:-55433}/media_manager_test \
		$(CURDIR)/$(PYTHON) -m pytest tests/ -v; status=$$?; cd $(CURDIR) && $(MAKE) test-db-down; exit $$status

# The whole backend suite with the Postgres-backed tests switched on. Starts
# its own throwaway postgres:16 container (loopback port TEST_PG_PORT, default
# 5439), sets TEST_DATABASE_URL, and removes the container afterwards.
test-db:
	PYTHON=$(CURDIR)/$(PYTHON) bash scripts/test-backend-db.sh

# Only the release / catalog tests that need a real Postgres, the same way.
test-releases:
	PYTHON=$(CURDIR)/$(PYTHON) bash scripts/test-releases.sh

# ── Local Development ─────────────────────────────────────────────────────────

dev-db:
	@test -f .env || { echo "No .env found: cp .env.example .env and fill it in first."; exit 1; }
	@echo "Starting development database (127.0.0.1:POSTGRES_HOST_PORT, default 5432)..."
	docker compose up postgres -d --wait
	@echo "Dev database is ready. Credentials: POSTGRES_USER / POSTGRES_PASSWORD / POSTGRES_DB in .env."

reset-library-to-ingest:
	bash scripts/reset-library-to-ingest.sh --yes

# ── Production (Docker only) ──────────────────────────────────────────────────

docker-up:
	docker compose up -d

docker-down:
	docker compose down
