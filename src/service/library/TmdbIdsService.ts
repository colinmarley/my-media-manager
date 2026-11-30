/**
 * Missing TMDB IDs: fill them in for movies and series in the background, and
 * review what was filled in and what was left for a person.
 * Routes: backend api/tmdb_backfill.py.
 */
import { api } from '../api/apiClient';

const enc = encodeURIComponent;

export interface TmdbIdsPreview {
  /** Movies and series with no TMDB ID. */
  missing: number;
  movies: number;
  series: number;
  /** How many a run looks at (the rest were left for a person by an earlier run). */
  toCheck: number;
  /** The record already names the ID: copied without asking TMDB. */
  fromRecord: number;
  byImdb: number;
  byTitle: number;
  withoutYear: number;
  leftForPerson: number;
  tmdbConfigured: boolean;
}

export type TmdbRunState = 'idle' | 'running' | 'done' | 'failed' | 'stopped';

export interface TmdbIdsRun {
  state: TmdbRunState;
  total: number;
  done: number;
  filled: number;
  copied: number;
  undecided: number;
  notFound: number;
  failed: number;
  alreadySet: number;
  skippedEarlier: number;
  retry: boolean;
  current: string | null;
  startedAt: string | null;
  finishedAt: string | null;
  error: string | null;
}

export interface TmdbCandidate {
  tmdbId: string;
  title: string;
  originalTitle: string | null;
  year: number | null;
  overview: string | null;
}

export type TmdbOutcome =
  | 'filled' | 'copied' | 'chosen' | 'undecided' | 'not_found' | 'failed' | 'already_set' | 'gone';

export interface TmdbIdResult {
  kind: 'movie' | 'series';
  id: string;
  title: string;
  year: number | null;
  imdbId: string | null;
  outcome: TmdbOutcome;
  method: 'imdb' | 'search' | 'record' | 'person' | null;
  tmdbId: string | null;
  candidates: TmdbCandidate[];
  reason: string | null;
  at: string;
}

export interface TmdbIdResults {
  saved: TmdbIdResult[];
  forPerson: TmdbIdResult[];
  other: TmdbIdResult[];
}

export const getTmdbIdsPreview = () => api.get<TmdbIdsPreview>('/api/catalog/tmdb-ids/preview');
export const getTmdbIdsRun = () => api.get<TmdbIdsRun>('/api/catalog/tmdb-ids/backfill/status');
export const startTmdbIdsRun = (retry = false) => api.post<TmdbIdsRun>('/api/catalog/tmdb-ids/backfill', { retry });
export const stopTmdbIdsRun = () => api.post<TmdbIdsRun>('/api/catalog/tmdb-ids/backfill/stop', {});
export const getTmdbIdResults = () => api.get<TmdbIdResults>('/api/catalog/tmdb-ids/results');

export function chooseTmdbId(result: Pick<TmdbIdResult, 'kind' | 'id'>, tmdbId: string): Promise<TmdbIdResult> {
  return api.post<TmdbIdResult>(
    `/api/catalog/tmdb-ids/results/${enc(result.kind)}/${enc(result.id)}/choose`, { tmdbId: tmdbId.trim() },
  );
}

/** "How it was found" for the list of titles filled in. */
export function methodLabel(result: TmdbIdResult): string {
  switch (result.method) {
    case 'imdb': return 'from its IMDb ID';
    case 'search': return 'by title and year';
    case 'record': return 'already in its record';
    case 'person': return 'picked by you';
    default: return '';
  }
}

/** A TMDB page for the ID, to check a candidate before picking it. */
export function tmdbUrl(kind: 'movie' | 'series', tmdbId: string): string {
  return `https://www.themoviedb.org/${kind === 'series' ? 'tv' : 'movie'}/${enc(tmdbId)}`;
}

/** One line for a candidate: "Solaris (2002), originally Солярис". */
export function candidateLabel(candidate: TmdbCandidate): string {
  const year = candidate.year ? ` (${candidate.year})` : '';
  const original = candidate.originalTitle ? `, originally ${candidate.originalTitle}` : '';
  return `${candidate.title || 'Untitled'}${year}${original}`;
}

/** The sentence under the run's progress bar or after it. */
export function runSummary(run: TmdbIdsRun): string {
  const saved = run.filled + run.copied;
  const left = run.undecided + run.notFound;
  const parts = [`${saved} filled in`, `${left} left for you`];
  if (run.failed) parts.push(`${run.failed} could not be looked up`);
  if (run.alreadySet) parts.push(`${run.alreadySet} got an ID some other way`);
  return `${run.done} of ${run.total} titles checked: ${parts.join(', ')}.`;
}

/** What a preview means in plain words. */
export function previewSummary(preview: TmdbIdsPreview): string {
  if (preview.missing === 0) return 'Every movie and series has a TMDB ID.';
  const kinds = `${preview.movies} movie${preview.movies === 1 ? '' : 's'} and ${preview.series} series`;
  const how = [
    preview.fromRecord ? `${preview.fromRecord} already named in their record` : '',
    preview.byImdb ? `${preview.byImdb} by IMDb ID` : '',
    preview.byTitle ? `${preview.byTitle} by title and year` : '',
  ].filter(Boolean).join(', ');
  const left = preview.leftForPerson ? ` ${preview.leftForPerson} from an earlier run are waiting for you below.` : '';
  return `${kinds} have no TMDB ID. A run would check ${preview.toCheck}${how ? ` (${how})` : ''}.${left}`;
}
