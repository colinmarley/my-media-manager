# Naming & Folder Conventions — Full Pipeline

This is the single reference for how a file's name is decided from the moment
it's ripped/digitized through to its final path in the Jellyfin library. It
spans two repos: `disc-ripper-service` (rips) and `my-media-manager` (ingest,
extras, and the catalog).

For the base movie/show ingest naming rules (folder structure, `[imdbid-...]`
tagging, filename collision handling), see
[`JELLYFIN_MEDIA_ORGANIZATION.md`](./JELLYFIN_MEDIA_ORGANIZATION.md) — this
document doesn't repeat those, it covers what that one doesn't: extras
and the disc-ripper-service side of naming.

## Pipeline Overview

```
disc-ripper-service                    my-media-manager
────────────────────                   ─────────────────
_build_dest_name()          ──────►    ingest watcher detects file
(job_manager.py)                       (FileWatcherService)
        │                                       │
        │ writes to shared                      ▼
        │ /ark/media/ingest             IngressQueueService
        │ bind mount                    parses filename, matches
        │                               TMDB/OMDB, scores confidence
        ▼                                       │
  rip record (PUT /api/rips/{id}                ▼
  or _rip_manifest.*.json)     AssignmentOrchestrator.auto_assign()
  says what each file is;      creates MediaAssignment + MediaFile rows
  the filename repeats it               │
                                        ▼
                            FileOrganizationService.organize_assignment()
                             moves file into Jellyfin folder structure
```

Files are delivered through the filesystem. What each file is travels in its
rip record (see below); the file name carries it too, for files that arrive
without one, which is why the suffix convention below has to match on both
sides.

## disc-ripper-service naming (`backend/services/job_manager.py::_build_dest_name`)

| Case | Output |
|---|---|
| Movie, single title | `Title (Year).mkv` |
| Movie, multiple titles (no content type set) | `Title (Year) - Version 2.mkv`, `- Version 3.mkv`, ... |
| Show, episode | `Title S01E03.mkv` or `Title S01E03 - Episode Name.mkv` (from `episode_map`, user-entered or TMDB-assigned) |
| Show, no map entry | `Title S{season}E{i+1}.mkv` (sequential fallback) |
| **Any title with a `content_type` set** | `Title (Year)-{suffix}.mkv`, e.g. `Title (Year)-trailer.mkv` |
| Duplicate content types on one disc | `Title (Year) 2-{suffix}.mkv`, `Title (Year) 3-{suffix}.mkv`, ... (number goes *before* the suffix so the suffix stays at the end of the filename — see below) |

`content_type` comes from `StartJobRequest.title_content_types`
(`{title_idx: category_slug}`), set per-title in the rip-configuration UI's
`ExtrasTypeSelector`. It always takes priority over the movie/episode naming
above — a title tagged as a trailer never gets `- Version N` naming, even on
a multi-title disc.

The ripper is the only place these names are worked out. The Rip page's
"Files the ripper will deliver" preview (`OutputNamesPreview`) sends the
start-job request it would send to the ripper's `POST /naming/preview`
(through `/api/disc-ripper`), and its extras dropdown lists the ripper's
`GET /naming/extras-types`; the page has no naming code of its own. A
ripper without the endpoint, or one that does not answer, leaves a
"preview unavailable" note and Start Rip works as before.

Folder placement: `_ingest_folder_name()` builds
`{Title} ({Year}) [imdbid-ttXXXXXXX]` (movies) or the same without the
episode suffix, with `Season {NN}` appended for shows. Extras land in the
**same folder as the main feature** at delivery time; my-media-manager files
them into their type folder (see below).

The ripper also reports what it ripped (`PUT /api/rips/{job_id}`, or the
`_rip_manifest.*.json` next to the files): for each file its disc title,
season / episode and content type. The ingest queue matches a file with a rip
record from that record, not from its name (`services/rip_records.py`).

## Extras Taxonomy (`my-media-manager/backend/services/extras_taxonomy.py`)

Single source of truth for extras handling: the category list, labels, the
Jellyfin folder of each category and the ripper's suffix tokens. If you add a
category, update the `CONTENT_TYPE_SUFFIX` dict in disc-ripper-service's
`job_manager.py` to match.

| Category slug | Label (default file name) | Jellyfin folder | Ripper suffix |
|---|---|---|---|
| `behind_the_scenes` | Behind the Scenes | `behind the scenes` | `-behindthescenes` |
| `deleted_scene` | Deleted Scene | `deleted scenes` | `-deletedscene` |
| `interview` | Interview | `interviews` | `-interview` |
| `featurette` | Featurette | `featurettes` | `-featurette` |
| `trailer` | Trailer | `trailers` | `-trailer` |
| `scene` | Scene | `scenes` | `-scene` |
| `sample` | Sample | `samples` | `-sample` |
| `short` | Short | `shorts` | `-short` |
| `clip` | Clip | `clips` | `-clip` |
| `blooper` | Blooper | `other` (Jellyfin has no bloopers folder) | `-blooper` |
| `other` | Other | `other` | `-other` |

### How extras are filed

Jellyfin reads these folders inside a movie folder, a series folder and a
season folder (there are no per-episode extras). The file name inside is free
and is what Jellyfin shows as the extra's title, so the library files an extra
as `<extras folder>/<name>.ext` (`extras_taxonomy.extra_relative_dir`):

```
Movies/Heat (1995) [imdbid-tt0113277]/featurettes/Making Of.mkv
TV Shows/Lost (2004) [imdbid-tt0411008]/Season 01/deleted scenes/Deleted Scene 2.mkv
TV Shows/Lost (2004) [imdbid-tt0411008]/behind the scenes/Cast Interviews.mkv
```

`<name>` is the name a person typed (`parsed_info.extras_name`; a real
`custom_name` from the rip is the starting value), else the category label.
Names are numbered per folder, case-insensitively, against the files on disk
and the other files of the same pass: `Featurette`, `Featurette 2`, ...
A show's extra goes to its season folder (`extras_scope = "season"`, the
season from the rip) or, with no season or `extras_scope = "series"`, to the
series folder. The organizer moves the ripper's same-stem sidecars (`.nfo`,
subtitles) with the file under the new name and writes no episode `.nfo` for
it. The suffix names (`Title (Year) 2-clip.mkv`) are only the ripper's
delivery names now; older library files named that way are still read as
extras (`library_path_parser`, `split_suffixed_stem`).

### The rip review (Inbox > Extras to confirm, `api/extras.py`)

The rip page picks an extra's type and assigns episodes by running time,
without the video. So a ripped extra (`ingress_hold_rip_extras`) and a TV
disc's episode (`ingress_hold_rip_episodes`), both on by default and
toggled in Settings > Server, wait in the queue (`needs_review`) until a
person confirms them in the review. There they can turn an extra into an
episode or back, change its type, name, season or series level, or the
episode's numbers and title; each change re-proposes the library path, and
confirming files the item. A title ripped without an episode assignment, or
held for read errors, is listed there too. A movie's main feature is not held.

An extra already in the library is changed with
`POST /api/catalog/media-files/{id}/extra-type` (`services/extra_type_change.py`):
it moves to the folder of the new type, name and season inside its title
folder, with its sidecars, recorded so Activity can undo it. An episode or
unclassified file of a title folder can be made an extra the same way.

The older `AssignmentExtraFile` review rows (`AssignmentExtraFile.confirmed`,
`file_organization_service.py::_get_source_files`) are still listed after the
held rip titles.

## Physical Media Linking

A rip or tape-ingest session can be linked to a catalog `Disc`/`Tape` record
(`/api/catalog/discs*`, `/api/catalog/tapes*`) — this is **not** encoded in
the filename at all. disc-ripper-service pushes the link via
`POST /api/catalog/link-source` (see `services/catalog_client.py`) right
after delivery, since that's the only point it has both the file paths and
the `catalog_disc_id` at the same time. If that call fails (service
unreachable), the rip still completes and ingests normally — it just won't
show up under the disc's "Files" list in `/discs` until
manually linked.
