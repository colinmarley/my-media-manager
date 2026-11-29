# Database Tables Reference

> `backend/db/models.py` and the migrations in `backend/alembic/versions/` are the source of
> truth. This page describes the older tables in prose and does not cover every newer one
> (disc sets, rips, tapes, compliance, ingest operations).

This document describes the PostgreSQL tables currently defined in the codebase.

**Source of truth:** `backend/db/models.py`

**Database layer:** async SQLAlchemy models backed by PostgreSQL.

---

## 1. Auth and Application Tables

| Table | Purpose | Key Fields |
|---|---|---|
| `app_config` | Simple key/value application settings store. | `key`, `value` |
| `sessions` | Tracks authenticated user sessions. | `session_id`, `created_at`, `expires_at`, `ip_address`, `user_agent` |

---

## 2. Media Catalog Tables

### `movies`
Stores movie-level catalog records and external metadata.

**Notable fields**
- `id`, `title`
- metadata such as `release_date`, `runtime`, `genres`, `languages`
- ratings and external IDs: `imdb_id`, `tmdb_id`, `rotten_tomatoes_id`, `metacritic_id`, `letterboxd_id`
- JSON payloads: `omdb_data`, `tmdb_data`, `assignment_summary`, `jellyfin_info`, `raw_data`

### `discs`
Tracks disc-specific metadata for physical media.

**Notable fields**
- `title`, `release_id`, `format`, `disc_number`, `barcode`, `region_code`
- `subtitles`, `contains_special_features`
- `video_files`, `image_files`, `raw_data`

### `series`
Stores TV series catalog records.

**Notable fields**
- `id`, `title`, `status`, `network`
- `running_years`, `total_seasons`, `total_episodes`
- ratings and IDs: `imdb_id`, `tmdb_id`, `tvdb_id`, `tv_maze_id`
- JSON payloads: `omdb_data`, `tmdb_data`, `series_summary`, `assignment_summary`, `jellyfin_info`, `raw_data`

### `seasons`
Season-level rows for a series.

**Notable fields**
- `series_id`, `series_title`, `season_number`
- `season_name`, `alternate_title`, `total_episodes`
- `episodes_with_files`, `total_files`, `total_file_size`
- unique constraint on `series_id + season_number`

### `episodes`
Episode-level metadata and file linkage.

**Notable fields**
- `series_id`, `season_id`, `season_number`, `episode_number`
- `title`, `overview`, `air_date`, `runtime`
- `imdb_id`, `tmdb_id`, `tvdb_id`
- file state: `has_file`, `file_id`, `file_count`, `jellyfin_filename`

### Loans (no table — recorded inside `raw_data`)

There is no `loans` table. The mobile app records lending **inside the lent
record's own `raw_data` JSONB document** (movies, series, discs and tapes can
all be lent), and `backend/services/catalog_stats.py` reads it back to produce
the "lent out" figure on `/dashboard/stats`. That service module states the
contract next to the code; this is the data-model view of it.

Two shapes occur, and a record counts as out while its **newest unreturned
loan** is open:

- **A loan list** under `loans` (also seen as `loanHistory` / `lendingHistory`),
  oldest first, each entry holding who (`loanedTo`, `lentTo`, `borrower`, …),
  when it left (`loanedAt`, `dateOut`, `date`, …), an optional `due`/`dueDate`,
  and how it came back — a return date (`returnedAt`, `dateBack`, `returnDate`,
  …), a return flag (`returned: true`), or a loan `status`/`loanStatus` that
  reads as back ("returned", "back"). A single object under `loans` instead of
  a list is one loan.
- **Bare fields on the record itself** — a borrower name (`loanedTo`, `lentTo`,
  `onLoanTo`, `borrower`) or a flag (`onLoan`, `loanOut`, `isLent`). A return
  marker on the record (`returnedAt`, `dateBack`, `returned: true`, …) or an
  explicit `onLoan: false` means the item is home again; mobile keeps the
  borrower name on the record after it is returned, so the marker, not the
  name, decides.

Notes for anything reading these fields:

- A record-level `status` is **not** a loan field. On `series` it is the series
  status (`Continuing` / `Ended` / …); only loan-scoped keys (`loanStatus`,
  `loanState`, or `status` inside a `loans[]` entry) describe lending.
- Because lending lives in a document, there is no way to query, index or
  paginate it in SQL; the stats endpoint aggregates it in Python over whole
  tables. Promoting lending to a `loans` table is the fix if it ever needs
  reporting beyond "how many are out".

---

## 5. File Inventory and Organization Tables

### `media_files`
Canonical file inventory table for files discovered in the library.

**Notable fields**
- path identity: `file_path`, `file_name`, `folder_path`, `relative_path`
- file facts: `file_size`, `checksum`, `created_date`, `modified_date`
- metadata: `video_metadata`, `audio_tracks`, `subtitle_tracks`, `parsed_info`
- organization state: `assignment_status`, `assigned_to_type`, `assigned_to_id`, `needs_organization`, `target_path`, `organization_status`

### `media_assignments`
Links physical files to movies, series, seasons, or episodes and tracks organization status.

**Notable fields**
- `primary_file_id`, `media_type`, `media_id`
- episode linkage: `series_id`, `season_id`, `season_number`, `episode_number`
- organization: `target_folder_structure`, `organization_status`, `organization_date`, `organization_error`, `operations`
- assignment tracking: `assigned_by`, `assigned_date`, `confidence`, `is_manual_assignment`, `match_data`, `notes`

### `assignment_extra_files`
Join table for non-primary files attached to an assignment.

**Keys**
- `assignment_id` → `media_assignments.id`
- `media_file_id` → `media_files.id`

## 6. Ingress Automation Tables

### `ingress_queue`
Main watcher/automation queue table for newly detected encoded files.

**Notable fields**
- source file info: `file_path`, `file_name`, `ingress_path`, `file_size`
- processing state: `status`, `priority`, `attempts`, `last_attempt`, `processed_at`, `last_error`
- matching data: `confidence_score`, `parsed_info`, `best_match`, `match_candidates`
- routing data: `assignment_id`, `media_duration_ms`, `proposed_path`

### `ingress_processing_history`
Durable audit log of watcher decisions and assignment outcomes.

**Notable fields**
- `queue_item_id`
- `snapshot` JSON containing the full event payload
- `created_at`

This is the main table to use later for training a local model from watcher decisions.

## 7. Generic Document Store

### `generic_data`
Flexible JSON document table used to replace miscellaneous Firestore collections.

**Notable fields**
- `id`
- `collection`
- `data`
- `created_at`, `updated_at`

This is useful for transitional or loosely structured app data that does not yet have a dedicated relational table.

---

## 8. Most Important Relationships

- `seasons.series_id` → `series.id`
- `episodes.series_id` → `series.id`
- `episodes.season_id` → `seasons.id`
- `media_assignments.primary_file_id` → `media_files.id`
- `ingress_queue.assignment_id` → `media_assignments.id`
- `assignment_extra_files` connects extra files to their assignment

---

## 9. Best Tables for Future Auto-Assignment Training

If the goal is to train a local model for automatic assignment, these are the most valuable tables:

1. `ingress_processing_history`
   - historical proposed and accepted assignment snapshots
2. `ingress_queue`
   - latest state of each queued file and its best match/proposed path
3. `media_assignments`
   - final accepted mapping between files and media entities

---

## 10. Maintenance Note

The schema is created from SQLAlchemy models during backend startup, and production-style migrations are intended to be handled by Alembic when needed.
