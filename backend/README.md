# Backend

Python FastAPI service that provides the REST API, database access, media file operations, and ingress processing pipeline.

## Stack

| Component | Technology |
|---|---|
| Framework | FastAPI (async) |
| ORM | SQLAlchemy (async, `asyncpg` driver) |
| Database | PostgreSQL 16 |
| Auth | HTTP-only session cookie, bcrypt passphrase |
| File watching | `watchdog` `PollingObserver` (SMB/NAS-compatible) |

## Running Locally

```bash
cd backend
python3 -m venv venv
source venv/bin/activate      # Windows: venv\Scripts\activate
pip install -r requirements-dev.txt

# Copy and fill in environment variables
cp .env.example .env

uvicorn main:app --reload --host 0.0.0.0 --port 8082   # listens on :8082
```

Interactive API docs: <http://localhost:8082/docs>

For the end-to-end user workflow this API serves (catalogue from the mobile
app → rip here → track what's ripped → locate a disc physically), see
[docs/guides/COLLECTION_CATALOGUING_WORKFLOW.md](../docs/guides/COLLECTION_CATALOGUING_WORKFLOW.md).

## Project Structure

```
backend/
├── main.py                     # App factory, lifespan, router registration
├── api/
│   ├── auth.py                 # Login, logout, session dependency
│   ├── catalog.py              # CRUD + reassignment for movies/series/discs
│   ├── file_browser.py         # Directory listing and file browsing
│   ├── file_operations.py      # Move, rename, delete file operations
│   ├── generic_data.py         # Generic key-value config store
│   ├── ingress_operations.py   # Ingress queue management and health
│   ├── metadata_operations.py  # File details for one path
│   └── posters.py              # Poster cache serving
├── config/
│   └── settings.py             # Pydantic-settings config (env vars)
├── db/
│   ├── database.py             # Engine, session factory, Base
│   ├── models.py               # SQLAlchemy ORM models
│   └── init/                   # SQL files run by Docker on first start
│       └── 002_add_rating_columns.sql
├── services/
│   ├── assignment_orchestrator.py    # Coordinates match → organise pipeline
│   ├── auto_matcher_service.py       # Filename → catalog entry matching
│   ├── file_organization_service.py  # Builds Jellyfin folder structures
│   ├── file_watcher_service.py       # PollingObserver for SMB/NAS paths
│   ├── filename_parser.py            # Filename → title/year/S/E extraction
│   ├── filesystem_manager.py         # Safe path validation, file I/O
│   ├── ingress_queue/                # In-memory ingress queue (one module per part, see __init__.py)
│   ├── ingress_queue_service.py      # Old import path; re-exports services/ingress_queue
│   ├── media_metadata_extractor.py   # Technical details of a media file
│   └── poster_cache_service.py       # Download + serve poster images
├── utils/
│   ├── exceptions.py           # Typed application exceptions
│   └── logging.py              # Structured logging setup
└── tests/
    ├── conftest.py             # Fixtures, test DB setup
    ├── test_auth.py
    ├── test_catalog.py
    └── test_generic_data.py
```

## API Modules

### `catalog.py` — `/api/catalog`

CRUD for the three main domain types plus disc reassignment.

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/catalog/movies` | List all movies |
| `GET` | `/api/catalog/movies/lookup` | Find by `imdbId` or `titleLower` |
| `GET` | `/api/catalog/movies/{id}` | Get one movie |
| `PUT` | `/api/catalog/movies/{id}` | Create or update a movie |
| `DELETE` | `/api/catalog/movies/{id}` | Delete a movie |
| `GET` | `/api/catalog/series` | List all series |
| `GET` | `/api/catalog/series/lookup` | Find by `imdbId` or `titleLower` |
| `GET` | `/api/catalog/series/{id}` | Get one series |
| `PUT` | `/api/catalog/series/{id}` | Create or update a series |
| `DELETE` | `/api/catalog/series/{id}` | Delete a series |
| `GET/PUT/DELETE` | `/api/catalog/discs/{id}` | Disc CRUD |
| `POST` | `/api/catalog/reassign-discs` | Move disc records between catalog entries |

#### Upsert behaviour (`PUT /movies/{id}` and `PUT /series/{id}`)

The upsert handler extracts every significant field from the request body into a dedicated column rather than relying solely on the `raw_data` JSONB blob. Extracted columns include:

- Core: `title`, `release_date`, `runtime`, `genres`, `languages`, `countries`
- OMDB: `awards`, `content_rating`, `imdb_rating`, `imdb_votes`, `metascore`, `box_office`
- TMDB: `tagline`, `tmdb_rating`, `tmdb_vote_count`, `tmdb_id`
- Series only: `status`, `network`, `total_seasons`, `total_episodes`
- Relations: `omdb_data` (full OMDB payload), `tmdb_data` (full TMDB payload), `id` fields

OMDB's `"N/A"` sentinel is coerced to `NULL` before storage.

#### Disc reassignment (`POST /api/catalog/reassign-discs`)

```json
{
  "discIds":     ["disc-uuid-1", "disc-uuid-2"],
  "fromMediaId": "source-catalog-id",
  "toMediaId":   "target-catalog-id",
  "toMediaType": "movie"
}
```

- Removes `discIds` entries from the source entry's `releases[].discIds`
- Adds them to a `_reassigned` release slot on the target entry
- Updates each `Disc` row's `raw_data.mediaId` / `raw_data.mediaType`

### `ingress_operations.py` — `/api/ingress`

Manages the in-memory ingress queue, health check (including NAS TCP connectivity), and manual assignment endpoint.

### `posters.py` — `/api/posters`

Serves cached poster images. On first request the image is downloaded from the OMDB/TMDB CDN and written to the `poster_cache` volume. Subsequent requests are served from disk. A daily re-check appends updated versions without deleting old ones.

## Database Schema

All tables live in the `public` schema. The ORM models are defined in `db/models.py`.

### Key tables

| Table | Purpose |
|---|---|
| `movies` | Movie catalog entries |
| `series` | TV series catalog entries |
| `seasons` | Season records linked to a series |
| `episodes` | Episode records linked to a season |
| `discs` | Individual physical disc records |
| `disc_sets` | Boxed sets grouping discs/tapes |
| `disc_media_links` | M2M — discs ↔ movies/series |

### Rating / metadata columns (added in migration `002`)

Both `movies` and `series` have these columns in addition to the base schema:

```
imdb_rating      TEXT        -- OMDB imdbRating
imdb_votes       TEXT        -- OMDB imdbVotes
metascore        TEXT        -- OMDB Metascore
content_rating   TEXT        -- OMDB Rated  (PG-13, TV-MA, …)
tagline          TEXT        -- TMDB tagline
tmdb_rating      TEXT        -- TMDB vote_average
tmdb_vote_count  INTEGER     -- TMDB vote_count
tmdb_data        JSONB       -- Full TMDB detail response
```

`movies` additionally has: `box_office`, `collection_id/name/order`

`series` additionally has: `total_seasons`, `total_episodes`, `status`, `network`

### Database migrations

Schema changes are Alembic revisions in `alembic/versions/`. The Docker image's
entrypoint (`docker-entrypoint.sh`) runs `alembic upgrade head` before uvicorn
starts and exits if it fails; `MIGRATE_ON_START=false` skips it. Outside Docker:

```bash
export DATABASE_URL=postgresql+asyncpg://<user>:<password>@127.0.0.1:5432/media_manager
alembic upgrade head
```

The baseline revision alters an existing schema, so a brand-new database must
be restored from a dump (see `docs/homelab-deploy.md`), not
built from Alembic alone.

## Environment Variables

See `.env.example` (and the root `.env.example` for the Docker deploy) for the full list. Key variables:

| Variable | Description |
|---|---|
| `DATABASE_URL` | `postgresql+asyncpg://user:pass@host:5432/db` |
| `MEDIA_LIBRARY_SESSION_COOKIE_SECURE` | `true` marks the session cookie Secure; only for an HTTPS-served web app (default `false`) |
| `MEDIA_LIBRARY_AUTH_LOGIN_*` | Wrong-passphrase limits: `MAX_FAILURES` (5) per address within `WINDOW_SECONDS` (900), then `LOCKOUT_SECONDS` (300); `GLOBAL_MAX_FAILURES` (30) across all addresses |
| `MEDIA_LIBRARY_AUTH_TRUSTED_PROXIES` | JSON list of proxy IPs/CIDRs whose `X-Forwarded-For` is believed when counting attempts (default `[]`) |
| `MEDIA_LIBRARY_DISC_RIPPER_URL` | disc-ripper-service base URL (compose: `DISC_RIPPER_URL`) |
| `MEDIA_LIBRARY_LOCALAI_URL` | LocalAI base URL (compose: `LOCALAI_URL`) |
| `MEDIA_LIBRARY_OMDB_API_KEY` | From https://www.omdbapi.com |
| `MEDIA_LIBRARY_TMDB_API_KEY` | From https://www.themoviedb.org |
| `JELLYFIN_DEST_BASE` | Destination root for organized media (e.g. `/ark/media/jellyfin`) |
| `JELLYFIN_URL` | Jellyfin address the backend calls for item lookups, e.g. `http://jellyfin:8096` (optional) |
| `JELLYFIN_PUBLIC_URL` | Jellyfin address a browser on the LAN opens; returned by `GET /api/server-info` (empty: `JELLYFIN_URL`) |
| `JELLYFIN_API_KEY` | Jellyfin API key (Dashboard > API Keys) so `GET /api/catalog/{movies,series}/{id}/jellyfin` can find the item; never returned |
| `MEDIA_LIBRARY_INGRESS_DEFAULT_PATHS` | Watched ingress folders (e.g. `["/ark/media/ingest"]`) |
| `NAS_HOST` | NAS hostname or IP (optional) |
| `MEDIA_LIBRARY_NAS_MOUNT_CHECK_PATH` | NAS mount health-check path (e.g. `/ark/media`) |
| `MEDIA_LIBRARY_POSTER_CACHE_DIR` | Override poster cache directory |
| `MEDIA_LIBRARY_INGEST_AI_MODE` | Ingest decision model: `off` (default) / `shadow` (answers stored, never act on the queue) / `assist` (a confident answer acts like a classification override) |
| `MEDIA_LIBRARY_INGEST_AI_MIN_CONFIDENCE` | 0-1 confidence the classifier applies, and the hard floor a triage bulk accept cannot go under (default `0.7`) |

## Tests

```bash
# Unit tests only (no database required)
cd backend
source venv/bin/activate
python -m pytest tests/ -v

# Integration tests (requires the test DB on 127.0.0.1:${TEST_DB_PORT:-55433})
# See the root README Testing section
```

Tests use the database URL `postgresql+asyncpg://media_user:test_password@localhost:${TEST_DB_PORT:-55433}/media_manager_test` set by `conftest.py` before any application modules are imported, so the production database is never touched.

## Movie Folder Reorganization Utility

To normalize already-processed movie folders for Jellyfin extras detection:

```bash
cd backend
python scripts/organize_processed_movies.py --dry-run
python scripts/organize_processed_movies.py --apply
```

What it does:

- Keeps/normalizes main-feature naming to match the movie folder.
- Classifies extras by Jellyfin suffix rules (for example `-featurette`, `.trailer`, `-behindthescenes`).
- Moves extras into supported Jellyfin extras folders (for example `trailers`, `featurettes`, `behind the scenes`, `extras`).
- Renames alternate versions to use Jellyfin's required `Movie Name - Label.ext` pattern.
