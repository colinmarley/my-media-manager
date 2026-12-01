# API Endpoints Quick Reference

## Base URL
```
http://localhost:8082
```

## Health & Status

### Get API Information
```http
GET /
```
Returns basic API information and version.

### Health Check
```http
GET /health
```
Returns service health status and availability of all components.

### Prometheus Metrics
```http
GET /metrics
```
Unauthenticated Prometheus text exposition (`text/plain; version=0.0.4`), scraped
from `<app-host>:8082` (the host running the backend) as job `media-manager`.

| Metric | Type | Labels |
| --- | --- | --- |
| `mm_http_requests_total` | counter | `method`, `path` (route template), `status` |
| `mm_http_request_duration_seconds` | histogram | `method`, `path`, `status` |
| `mm_catalog_items` | gauge | `type` = movie / series / disc / tape |
| `mm_ingest_queue_items` | gauge | `status` = pending / processing / auto_assigned / needs_review / failed / completed / ignored / dismissed |
| `mm_compliance_findings_open`, `mm_media_assignments_total`, `mm_poster_cache_files`, `mm_sessions_active` | gauge | — |

`path` is always a route template (`/api/posters/{media_type}/{media_id}`) or
`unmatched`, never a raw URL, so the series count stays bounded. Gauges are
recounted at most once per 60s and keep their previous value if a count query fails
(`mm_metrics_domain_gauge_errors_total`); scrapes of `/metrics` are not instrumented.

Add the scrape job to your Prometheus `prometheus.yml`:
```yaml
- job_name: media-manager
  static_configs:
    - targets: ['<app-host>:8082']
```

---

## Everything else

The running backend serves the full, current list of endpoints with their request and
response shapes at `/docs` (Swagger) and `/openapi.json`. This page only keeps the
parts that need more explanation than a schema gives.

Every `/api/*` route except sign-in needs a signed-in session cookie or a mobile bearer
token, catalog reads included; `/health` and `/metrics` are open. The exceptions:

- the routes disc-ripper-service calls (`GET /api/catalog/discs/search`,
  `GET /api/catalog/discs/{id}`, `POST /api/catalog/discs`, `POST /api/catalog/link-source`,
  `PUT /api/rips/{job_id}`) also take the ripper service token, and are open while
  `RIPPER_SERVICE_TOKEN` is unset (see `docs/homelab-deploy.md`);
- the poster and photo images (`GET /api/posters/...`, `GET /api/media-images/...`) are
  still open, because image tags (and the phone app's cover thumbnails) load them
  without a bearer header.

---

## Ingress Queue Triage (`/api/ingress/queue`)

### List Queue Groups
```http
GET /api/ingress/queue/groups
```
Groups the persisted `ingress_queue` rows in Postgres by (media type, ingress path, normalized
title) and returns one page of groups with per-status counts, confidence range, queued timestamps
and preview items — so a backlog detected before a restart can be triaged without re-scanning.
`status`, `mediaType` (`movie` / `series` / `episode` / `unclassified`) and `ingressPath` accept
comma-separated values; `q` (alias `search`) matches file name, path, group title and proposed
path; `limit` is 1-50 groups and `previewSize` 0-10 items per group. An unknown `groupBy` returns
400 with `code: "INVALID_GROUP_BY"`.

- `groupBy=parsed_title` (default) groups by `{media_type, ingress_path, title}`, where `title` is
  `lower(trim(regexp_replace(coalesce(best_match->>'title', parsed_info->>'title'), '\s+', ' ', 'g')))`,
  and a row whose JSON columns hold no title at all lands in one `(unparsed)` bucket rather than
  one group per file name.
- `groupBy=source_folder` groups by `{media_type, ingress_path, title, source_folder}` with
  `title: null`. `source_folder` is the rip folder *under* the watched ingress root — the first path
  segment of `file_path` below `ingress_path` — so `/ark/ingest/The.Matrix.1999.DISC1/DISC1/movie.mkv`
  under `/ark/ingest` groups as `The.Matrix.1999.DISC1`, and two rips dropped under one watched root
  stay two groups. Files sitting directly in the ingress root share the `""` bucket, and
  `ingress_path` stays part of the key so identically named rip folders under different watched
  roots never merge.
- Each group also carries an `ai_summary` roll-up of the Jev ingest-classifier answers among its
  triageable items, read out of `parsed_info->'ai_classification'` — the key the decision model writes
  (epic #17). `agree` counts answers that match the filename parser's hint
  (`parsed_info->>'classification_hint'`, main feature when it had none), `conflict` the ones that do
  not, and `min_confidence` is the weakest answer in the group (`null` when nothing answered). A manual
  `classification_override` outranks the answer and is deliberately left out of the comparison, so a
  human correction never reads as a second machine opinion.
- That makes `ai_summary` the *AI vs parser* axis the triage rows show. It is not a measure of *AI vs
  what the human finally chose*; that comparison is only in the `classification_updated` history events
  (`classification_override` against `ai_label`); the report endpoint that summed it has been removed.

**Response:**
```json
{
  "success": true,
  "data": {
    "groups": [{
      "group_key": {"media_type": "movie", "ingress_path": "/ark/ingest", "title": "the matrix"},
      "item_count": 3,
      "matching_count": 2,
      "status_counts": {"pending": 2, "failed": 1},
      "confidence_min": 40,
      "confidence_max": 91,
      "first_queued_at": "2026-05-01T12:00:00+00:00",
      "last_queued_at": "2026-05-01T12:30:00+00:00",
      "ai_summary": {"answered": 2, "missing": 0, "agree": 1, "conflict": 1, "min_confidence": 0.61},
      "preview_items": [{"id": "…", "file_name": "The.Matrix.2000.mkv", "status": "pending"}]
    }],
    "total_groups": 1,
    "total_items": 2,
    "status_counts": {"pending": 2, "processing": 0, "auto_assigned": 0, "needs_review": 0, "failed": 1, "completed": 0, "ignored": 0},
    "ai": {"mode": "shadow", "min_confidence": 0.7},
    "group_by": "parsed_title",
    "limit": 25,
    "offset": 0,
    "preview_size": 5
  }
}
```

With `groupBy=source_folder` the group instead carries
`"group_key": {"media_type": "movie", "ingress_path": "/ark/ingest", "title": null, "source_folder": "The.Matrix.1999.DISC1"}`.

The top-level `ai` block reports how those answers were produced: `mode` is
`MEDIA_LIBRARY_INGEST_AI_MODE` (`off` / `shadow` / `assist`, unknown values read as `off`) and
`min_confidence` is `MEDIA_LIBRARY_INGEST_AI_MIN_CONFIDENCE` (default `0.7`) — the floor the
classifier applied and the floor a bulk accept can raise but never lower. A preview item carries its
own answer at `parsed_info.ai_classification` (`label`, `confidence`, `probabilities`, `model`,
`classified_at`, …), which is what the triage row shows per file; a file with no answer shows that as
"no AI answer" rather than an error.

### Bulk Queue Action
```http
POST /api/ingress/queue/bulk
Content-Type: application/json

{
  "action": "ignore",
  "itemIds": ["0f6a…"],
  "group": {"media_type": "movie", "ingress_path": "/ark/ingest", "title": "the matrix"},
  "statuses": ["pending", "failed"],
  "excludeItemIds": ["9c2d…"],
  "classification": "special_feature",
  "min_confidence": 0.8
}
```
Applies one `action` to `itemIds` and/or every item resolved from a `group` selector, item by item,
so partial success is reported instead of failing the batch: `accept` runs the normal
assignment/organize path, `ignore` sets the terminal `ignored` status (excluded from pending
selection and failed-item auto-retry), `retry` re-queues an item and `classify` needs a
`classification` of `main_feature` / `special_feature` / `alternate_version`. `statuses` and
`excludeItemIds` narrow a group selection, and a `group` selector may omit `media_type` and/or
`title` — for `groupBy=source_folder` it addresses one rip folder with `source_folder` instead — so
the `group_key` returned by the listing feeds straight back in. Each mutated item records exactly one
`ingress_processing_history` row carrying the batch's `batch_id`, `action` and `source: "bulk"`.

**Response:**
```json
{
  "success": true,
  "data": {
    "batch_id": "3b1e…",
    "action": "ignore",
    "requested": 2,
    "succeeded": 1,
    "failed": 1,
    "skipped": 0,
    "group_truncated": false,
    "group_limit": 1000,
    "results": [
      {"item_id": "0f6a…", "action": "ignore", "status": "succeeded", "item_status": "ignored", "error": null},
      {"item_id": "9c2d…", "action": "ignore", "status": "failed", "item_status": null, "error": "Queue item not found"}
    ]
  }
}
```

`min_confidence` (0-1) gates the action on the Jev answer stored at
`parsed_info->'ai_classification'`: an item with no answer, or with one under the threshold, comes
back `status: "skipped"` with its own error line instead of being applied. It applies to whichever
action it is sent with — the triage UI sends it on `accept` only. The configured
`MEDIA_LIBRARY_INGEST_AI_MIN_CONFIDENCE` is a hard lower bound, so the threshold actually applied is
the higher of the two and comes back as `confidence_floor` (`null` when nothing was gated); other
actions ignore the field, and a value outside 0-1 returns 422. Accepting without `min_confidence`
keeps the ungated behaviour, because `MEDIA_LIBRARY_INGEST_AI_MODE=off` means there is no answer to
gate on.

Requests without a valid `action`, without `itemIds`/`group`, or with an unknown `classification`
return 400 with `code: "INVALID_BULK_REQUEST"`.

A `group` selector acts on at most `group_limit` (1000) items, oldest `queued_at` first. When more
matched, `group_truncated` is `true`; repeat the request (a status filter that excludes the new
outcome moves on to the next items) or narrow the selector.

If the queue table can't be queried, `GET /api/ingress/queue/groups` and this endpoint return 503
with `code: "TRIAGE_QUERY_FAILED"` instead of an empty result.

Bulk actions and the single-item queue endpoints (`/retry`, `/assign`, `/classification`,
`/mark-complete`) first load a row that only exists in Postgres into the queue, so items detected
before a restart stay actionable without re-scanning the ingress folder.

An item in `processing` belongs to the auto-processor, which would overwrite any outcome when it
saves. Bulk actions report such items as `skipped`, and `POST /api/ingress/queue/mark-complete`
returns 409 with `code: "QUEUE_ITEM_BUSY"`; retry once processing finishes.

An `ignored` file stays ignored when the watcher sees it again, including after a backend restart
(the backend indexes persisted rows by `file_path` at startup). A re-detected file updates its
existing row instead of adding a new one. An explicit `POST /api/ingress/queue/add-files` may still
re-queue an ignored file.

### Re-classify A Queue Folder With Jev
```http
POST /api/ingress/queue/ai-classify
Content-Type: application/json

{"itemId": "0f6a…"}
```
Runs the ingest decision model on the folder this queue item belongs to *now*, whatever the configured
mode, and stores each answer at `parsed_info->'ai_classification'` — the same classifier the watcher
already uses, reached through the queue service, so there is never a second one. One item id is
enough: the model answers every file in that folder from it, which is what the triage page's
per-group "Re-classify with Jev" action posts.

**Response:**
```json
{
  "success": true,
  "data": {
    "mode": "shadow",
    "classifications": {
      "0f6a…": {"label": "alternate_version", "confidence": 0.83, "model": "jev-decisions"}
    }
  }
}
```
`classifications` is one entry per file the model labelled, keyed by queue item id (a client should
also accept the array form, which is what a listing of stored answers sends); files the model could not
read are left out and get `parsed_info.ai_classification_failed` instead. `success` is `false` when the
model ran but answered nothing for this folder. A backend built without
the classifier (`MEDIA_LIBRARY_INGEST_AI_MODE` unset/`off`) returns 503 with
`code: "INGEST_AI_NOT_CONFIGURED"` rather than guessing at a label, and an id that is not in the queue
returns 404 with `code: "QUEUE_ITEM_NOT_FOUND"`.

---

## Activity (`/api/activity`)

What the app did to files, newest first, and undo. Needs a session cookie or a mobile token.

### List Activity
```http
GET /api/activity?kind=all&limit=50&offset=0
```
`kind` is `all`, `filed` (Inbox items moved into the library), `renamed` (renames and
compliance fixes) or `ignored` (ignored and dismissed Inbox files that are still in the
ingest folder).

**Response:**
```json
{
  "items": [
    {
      "id": "batch:6a0c...",
      "kind": "renamed",
      "at": "2026-11-24T03:18:16+00:00",
      "name": "Heat (1995).mkv",
      "from": "/library/Movies/Heat (1995)/heat.mkv",
      "to": "/library/Movies/Heat (1995)/Heat (1995).mkv",
      "fileCount": 2,
      "files": [{"from": "...", "to": "..."}],
      "state": "done",
      "undoneAt": null,
      "error": null,
      "canUndo": true,
      "blockedReason": null
    }
  ],
  "total": 1,
  "counts": {"all": 1, "filed": 0, "renamed": 1, "ignored": 0}
}
```
`id` is `item:<queue id>`, `batch:<batch id>`, `op:<operation id>` or `queue:<queue id>`.
`state` is `done`, `undone` or `failed`. `canUndo` is false with a `blockedReason` when the
file was moved again by a later change.

### Undo
```http
POST /api/activity/undo
```
**Request Body:**
```json
{"id": "batch:6a0c..."}
```
A filed item goes back to the ingest folder and to review; a rename or compliance fix is
moved back; an ignored or dismissed file returns to the Inbox as `pending`. `409` with
`detail.problems` when the files no longer match what was recorded (nothing is touched),
or when an ignored file has left the ingest folder.

