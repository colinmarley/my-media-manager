/**
 * Editing a library title from its page: the values the form starts from, the save, and the
 * IMDb / TMDB lookup that fills the form. Routes: backend api/title_edit.py.
 */
import { api, ApiError } from '../api/apiClient';

const enc = encodeURIComponent;

export type TitleEditField = 'title' | 'year' | 'type' | 'imdbId' | 'tmdbId';

export interface TitleEditValues {
  title: string;
  year: number | null;
  type: string;
  imdbId: string | null;
  tmdbId: string | null;
}

export interface TitleEditInfo {
  id: string;
  catalogType: 'movie' | 'series';
  mediaType: string;
  values: TitleEditValues;
  /** The types this title may be given; a show has only its own. */
  types: string[];
  /** False when the server has no IMDb (OMDb) or TMDB key. */
  lookupAvailable: boolean;
}

export interface TitleEditRequest {
  title?: string;
  year?: string | number | null;
  type?: string;
  imdbId?: string | null;
  tmdbId?: string | null;
  /** Fetch plot, cast and ratings again from IMDb and TMDB. */
  refresh?: boolean;
}

export interface TitleEditResult {
  id: string;
  catalogType: 'movie' | 'series';
  mediaType: string;
  changed: TitleEditField[];
  refreshed: { imdb: boolean; tmdb: boolean } | null;
}

export interface MetadataLookupResult {
  found: boolean;
  title: string | null;
  year: number | null;
  imdbId: string | null;
  tmdbId: string | null;
  overview: string | null;
  sources: string[];
}

export function getTitleEdit(mediaType: string, mediaId: string): Promise<TitleEditInfo> {
  return api.get<TitleEditInfo>(`/api/catalog/media/${enc(mediaType)}/${enc(mediaId)}/edit`);
}

export function saveTitleEdit(mediaType: string, mediaId: string, body: TitleEditRequest): Promise<TitleEditResult> {
  return api.patch<TitleEditResult>(`/api/catalog/media/${enc(mediaType)}/${enc(mediaId)}`, body);
}

export function lookupMetadata(body: {
  catalogType: 'movie' | 'series';
  imdbId?: string;
  tmdbId?: string;
  title?: string;
  year?: string;
}): Promise<MetadataLookupResult> {
  return api.post<MetadataLookupResult>('/api/catalog/metadata-lookup', body);
}

/** The server's sentence for a refused edit, and the input it is about when it names one. */
export function titleEditError(error: unknown): { field: TitleEditField | null; message: string } {
  if (error instanceof ApiError) {
    try {
      const detail = (JSON.parse(error.body) as { detail?: unknown }).detail;
      if (typeof detail === 'string' && detail) return { field: null, message: detail };
      const { field, message } = (detail ?? {}) as { field?: TitleEditField; message?: string };
      if (typeof message === 'string' && message) return { field: field ?? null, message };
    } catch {
      // Not JSON: fall through.
    }
  }
  return { field: null, message: error instanceof Error ? error.message : 'The change could not be saved.' };
}
