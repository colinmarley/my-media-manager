'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import MediaAssignmentSearchService, {
  type SearchResult,
  type SourceFailure,
  type TitleMediaType,
  type TitleSource,
} from '@/service/library/MediaAssignmentSearchService';

export type TitleSearchMode = 'title' | 'imdb_id';
export type TitleSearchStatus = 'idle' | 'loading' | 'done' | 'error';

export const SOURCE_NAMES: Record<TitleSource, string> = { catalog: 'Catalog', omdb: 'OMDb', tmdb: 'TMDB' };

/** "OMDb search failed: <the backend's reason>" */
export const describeFailure = (failure: SourceFailure) =>
  `${SOURCE_NAMES[failure.source]} search failed: ${failure.message}`;

export interface UseTitleSearchOptions {
  mediaType: TitleMediaType;
  sources: TitleSource[];
  /** Keep at most this many results (the Rip page shows eight). */
  limit?: number;
  /** Search this many milliseconds after typing stops; without it a search waits for search(). */
  debounceMs?: number;
}

/**
 * The state behind TitleSearch: the query, the search mode (title or IMDb id), the results and
 * whether they are loading, empty or failed. A reply to an older query is dropped.
 *
 * When every source fails the search is in error with their reasons; when only some do, their
 * results are kept and `warnings` says which source failed and why.
 */
export default function useTitleSearch({ mediaType, sources, limit, debounceMs }: UseTitleSearchOptions) {
  const [query, setQueryState] = useState('');
  const [mode, setModeState] = useState<TitleSearchMode>('title');
  const [results, setResults] = useState<SearchResult[]>([]);
  const [status, setStatus] = useState<TitleSearchStatus>('idle');
  const [error, setError] = useState<string | null>(null);
  const [warnings, setWarnings] = useState<SourceFailure[]>([]);
  const requestId = useRef(0);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const sourcesKey = sources.join(',');

  const clearTimer = () => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
  };

  const reset = useCallback(() => {
    clearTimer();
    requestId.current += 1;
    setResults([]);
    setStatus('idle');
    setError(null);
    setWarnings([]);
  }, []);

  const run = useCallback(async (text: string, runMode: TitleSearchMode): Promise<SearchResult[]> => {
    clearTimer();
    const trimmed = text.trim();
    if (!trimmed) {
      reset();
      return [];
    }
    const id = ++requestId.current;
    setStatus('loading');
    setError(null);
    setWarnings([]);
    const fail = (message: string) => {
      setResults([]);
      setStatus('error');
      setError(message);
      return [] as SearchResult[];
    };
    try {
      const searched = sourcesKey.split(',').filter(Boolean) as TitleSource[];
      const { results: found, failures } = runMode === 'imdb_id'
        ? { results: [await MediaAssignmentSearchService.lookupImdbId(trimmed)], failures: [] as SourceFailure[] }
        : await MediaAssignmentSearchService.searchDetailed(trimmed, mediaType, searched);
      if (id !== requestId.current) return [];
      if (failures.length > 0 && failures.length >= searched.length) {
        return fail(failures.length === 1 ? failures[0].message : failures.map(describeFailure).join(' '));
      }
      const kept = limit ? found.slice(0, limit) : found;
      setResults(kept);
      setWarnings(failures);
      setStatus('done');
      return kept;
    } catch (err) {
      if (id !== requestId.current) return [];
      return fail(err instanceof Error && err.message ? err.message : 'Search failed. Please try again.');
    }
  }, [mediaType, sourcesKey, limit, reset]);

  const setQuery = useCallback((text: string) => {
    setQueryState(text);
    if (debounceMs && mode === 'title') {
      clearTimer();
      timer.current = setTimeout(() => { void run(text, 'title'); }, debounceMs);
    }
  }, [debounceMs, mode, run]);

  const setMode = useCallback((next: TitleSearchMode) => {
    setModeState(next);
    setQueryState('');
    reset();
  }, [reset]);

  const search = useCallback(() => run(query, mode), [run, query, mode]);

  // Results for another type or source are not results for this one. (An IMDb id names one
  // title whatever the type, so a lookup's result stays.)
  const firstRender = useRef(true);
  useEffect(() => {
    if (firstRender.current) {
      firstRender.current = false;
      return;
    }
    if (mode === 'title') reset();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mediaType, sourcesKey]);

  useEffect(() => clearTimer, []);

  return { query, setQuery, mode, setMode, results, status, error, warnings, search, reset };
}
