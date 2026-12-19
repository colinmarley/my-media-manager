/** What a held rip title is filed as: an extra (with a type) or an episode of the show. */
export type HeldKind = 'extra' | 'episode';

/** Where a show's extra is filed: with one season, or with the whole series. */
export type ExtraScope = 'season' | 'series';

/**
 * One item of GET /api/media/extras/pending.
 *
 * `source: 'rip'` is a ripped title held in the ingest queue until a person confirms what it
 * is (an episode, or a kind of extra) and the name it is filed under. Other rows are the older
 * shape: an extra already in the library whose type was guessed, confirmed with a type only.
 */
export interface PendingExtra {
  id: string;
  assignmentId: string | null;
  mediaFileId: string | null;
  category: string | null;
  /** 'rip': a ripped title held in the ingest queue until it is confirmed. */
  source: string | null;
  confirmed: boolean;
  createdAt: string | null;
  fileName: string;
  filePath: string;
  fileSize: number | null;
  // Held rip titles only.
  queueItemId?: string | null;
  kind?: HeldKind | null;
  mediaType?: 'movie' | 'show' | null;
  /** The name typed for an extra; null means the default name (see proposedPath). */
  name?: string | null;
  scope?: ExtraScope | null;
  season?: number | null;
  episode?: number | null;
  /** The last episode when one file holds several (a double episode). */
  episodeEnd?: number | null;
  episodeTitle?: string | null;
  /** Why the title waits here, in a sentence. */
  holdReason?: string | null;
  durationMs?: number | null;
  title?: string | null;
  year?: number | string | null;
  imdbId?: string | null;
  tmdbId?: string | number | null;
  ripId?: string | null;
  discId?: string | null;
  /** Where confirming will file it, relative to the library, with forward slashes. */
  proposedPath?: string | null;
  /**
   * Held episodes: files already in the library for the same episode (library-relative paths).
   * Confirming does not replace them; the new file is filed beside them.
   */
  existingCopies?: string[];
  discTitleIndex?: number | null;
  hasContactSheet?: boolean;
  /** After a save or confirm: the queue item's status ('completed', or 'failed' with `error`). */
  queueStatus?: string | null;
  error?: string | null;
}

/** PATCH /api/media/extras/{id}. `name: ''` goes back to the default name. */
export interface HeldItemUpdate {
  kind?: HeldKind;
  category?: string;
  name?: string;
  scope?: ExtraScope;
  season?: number;
  episode?: number;
  episodeEnd?: number | null;
  episodeTitle?: string | null;
  confirmed?: boolean;
}

/** One answer of POST /api/media/extras/confirm. */
export interface ConfirmResult {
  id: string;
  ok: boolean;
  queueStatus: string | null;
  error: string | null;
  proposedPath: string | null;
}

/** GET /api/media/extras/category-info: each type of extra, its label and its Jellyfin folder. */
export interface ExtraCategoryInfo {
  category: string;
  label: string;
  folder: string;
}

/** One audio track of a held extra, in file order (``index`` is what the preview's ``audio`` takes). */
export interface ExtraAudioTrack {
  index: number;
  codec: string | null;
  channels: number | null;
  language: string | null;
  title: string | null;
  default: boolean;
  /** Marked as a commentary track in the file. */
  commentary: boolean;
}

export interface ExtraPlaybackInfo {
  durationSeconds: number | null;
  audioTracks: ExtraAudioTrack[];
}
