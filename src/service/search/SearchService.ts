/**
 * The top bar's search box: GET /api/search (backend api/search.py). One request looks through
 * titles, discs and tapes, library files and shelves and answers with the matches grouped.
 */
import { api } from '../api/apiClient';
import type { StorageType } from '@/types/catalog/Common.type';

/** The fewest characters the server searches for. */
export const MIN_SEARCH_LENGTH = 2;
/** Matches shown per group. */
export const SEARCH_GROUP_LIMIT = 5;

export interface TitleSearchResult {
  kind: 'title';
  id: string;
  /** The title page's route type: movie, series, documentary, live_performance, home_video, needs_review. */
  mediaType: string;
  title: string;
  year: string | null;
}

export interface DiscSearchResult {
  kind: 'disc';
  id: string;
  title: string;
  format: string | null;
  storageType: StorageType | null;
  storageId: string | null;
}

export interface TapeSearchResult {
  kind: 'tape';
  id: string;
  title: string;
  tapeLabel: string | null;
  tapeType: string | null;
  storageType: StorageType | null;
  storageId: string | null;
}

export interface FileSearchResult {
  kind: 'file';
  id: string;
  fileName: string;
  /** ingest / library / other; null when the inventory has not placed it. */
  location: string | null;
  role: string | null;
  seasonNumber: number | null;
  episodeNumber: number | null;
  missing: boolean;
  discId: string | null;
  tapeId: string | null;
  /** The title the file belongs to, when it is linked to one. */
  title: { id: string; mediaType: string; title: string } | null;
}

export interface LocationSearchResult {
  kind: 'location';
  storageType: StorageType;
  storageId: string;
  name: string | null;
}

export type SearchResult =
  | TitleSearchResult
  | DiscSearchResult
  | TapeSearchResult
  | FileSearchResult
  | LocationSearchResult;

export type SearchGroupKind = 'titles' | 'discs' | 'files' | 'locations';

export interface SearchGroup {
  kind: SearchGroupKind;
  label: string;
  items: SearchResult[];
  /** The group had more matches than it shows. */
  more: boolean;
}

export interface SearchResponse {
  query: string;
  groups: SearchGroup[];
}

export function searchEverything(query: string, limit = SEARCH_GROUP_LIMIT): Promise<SearchResponse> {
  const params = new URLSearchParams({ q: query, limit: String(limit) });
  return api.get<SearchResponse>(`/api/search?${params.toString()}`);
}
