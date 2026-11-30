/**
 * Seasons and episodes of a series, fetched from TMDB, and which ones have a file.
 * Routes: backend api/episodes.py.
 */
import { api, ApiError } from '../api/apiClient';

const enc = encodeURIComponent;

/** have: a file is in the library; missing: aired, no file; upcoming: not aired yet (or no air date). */
export type EpisodeState = 'have' | 'missing' | 'upcoming';

export interface EpisodeInfo {
  id: string;
  seasonNumber: number;
  episodeNumber: number;
  title: string | null;
  airDate: string | null;
  runtime: number | null;
  overview: string | null;
  hasFile: boolean;
  fileCount: number;
  fileIds: string[];
  state: EpisodeState;
}

export interface SeasonInfo {
  id: string;
  seasonNumber: number;
  name: string | null;
  airDate: string | null;
  episodeCount: number;
  haveCount: number;
  missingCount: number;
  upcomingCount: number;
  episodes: EpisodeInfo[];
}

export interface SeriesEpisodes {
  seriesId: string;
  title: string;
  tmdbId: string | null;
  imdbId: string | null;
  /** False when the series has neither a TMDB nor an IMDb ID, so it cannot be fetched. */
  hasIds: boolean;
  /** False when the server has no TMDB key. */
  tmdbConfigured: boolean;
  /** When the episodes were last fetched; null = never. */
  syncedAt: string | null;
  seasons: SeasonInfo[];
  totals: { episodes: number; have: number; missing: number; upcoming: number };
}

export type SyncResult =
  | {
      seriesId: string;
      status: 'synced';
      tmdbId: string;
      seasons: number;
      episodes: number;
      added: number;
      updated: number;
      removed: number;
      withFiles: number;
      missing: number;
      upcoming: number;
      unmatchedFiles: number;
      failedSeasons: { seasonNumber: number; error: string }[];
    }
  | { seriesId: string; status: 'skipped'; reason: string; message: string };

export interface SyncAllStatus {
  state: 'idle' | 'running' | 'done' | 'failed';
  total: number;
  done: number;
  synced: number;
  skipped: number;
  failed: number;
  current: string | null;
  failures: { seriesId: string; title: string; error: string }[];
  skips: { seriesId: string; title: string; reason: string; message: string }[];
  startedAt: string | null;
  finishedAt: string | null;
  error: string | null;
}

/** A big show is one TMDB call per season, spaced out: allow two minutes. */
const SYNC_TIMEOUT_MS = 120_000;

export function getSeriesEpisodes(seriesId: string): Promise<SeriesEpisodes> {
  return api.get<SeriesEpisodes>(`/api/catalog/series/${enc(seriesId)}/episodes`);
}

export function syncSeriesEpisodes(seriesId: string): Promise<SyncResult> {
  return api.post<SyncResult>(`/api/catalog/series/${enc(seriesId)}/episodes/sync`, {}, SYNC_TIMEOUT_MS);
}

export function startSyncAll(): Promise<SyncAllStatus> {
  return api.post<SyncAllStatus>('/api/catalog/episodes/sync-all', {});
}

export function getSyncAllStatus(): Promise<SyncAllStatus> {
  return api.get<SyncAllStatus>('/api/catalog/episodes/sync-all/status');
}

/** The server's sentence for a failed call. */
export function episodesError(error: unknown, fallback = 'Something went wrong.'): string {
  if (error instanceof ApiError) {
    try {
      const detail = (JSON.parse(error.body) as { detail?: unknown }).detail;
      if (typeof detail === 'string' && detail) return detail;
      const message = (detail as { message?: unknown } | null)?.message;
      if (typeof message === 'string' && message) return message;
    } catch {
      // Not JSON: fall through.
    }
  }
  return error instanceof Error && error.message ? error.message : fallback;
}
