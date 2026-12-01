/**
 * TMDB lookups, through the backend (api/metadata_search.py: /api/metadata-search/tmdb/...).
 * The TMDB key lives only on the server; each route answers with TMDB's own reply, so callers
 * read the same fields as before. Poster and still URLs (image.tmdb.org) need no key.
 */
import { api } from '../api/apiClient';

const BASE = '/api/metadata-search/tmdb';
const enc = encodeURIComponent;

/** A TMDB id from a caller, as a whole number for the address (never free text). */
const id = (value: number): number => {
  const n = Math.trunc(Number(value));
  if (!Number.isFinite(n) || n < 0) throw new Error('Not a valid TMDB ID.');
  return n;
};

const TmdbService = {
  /** Details of a movie by its TMDB id. */
  getMovieDetails: (movieId: number) => api.get<any>(`${BASE}/movie/${id(movieId)}`),

  /** Search movies by title. */
  searchMovies: (query: string) => api.get<any>(`${BASE}/search/movie?query=${enc(query)}`),

  /** Search TV series by title. */
  searchTV: (query: string) => api.get<any>(`${BASE}/search/tv?query=${enc(query)}`),

  /** The first TV series TMDB has for an IMDb id, or undefined. */
  findTVSeriesByImdbId: async (imdbId: string) => {
    const data = await api.get<any>(`${BASE}/find/${enc(imdbId.trim())}`);
    return data?.tv_results?.[0];
  },

  /** TV series details (seasons among them) by TMDB id. */
  getTVSeriesDetails: (seriesId: number) => api.get<any>(`${BASE}/tv/${id(seriesId)}`),

  /** External ids of a TV series (imdb_id when TMDB has one). */
  getTVSeriesExternalIds: (seriesId: number) => api.get<any>(`${BASE}/tv/${id(seriesId)}/external_ids`),

  /** One season with its episodes. */
  getSeasonDetails: (seriesId: number, seasonNumber: number) =>
    api.get<any>(`${BASE}/tv/${id(seriesId)}/season/${id(seasonNumber)}`),

  /** One episode. */
  getEpisodeDetails: (seriesId: number, seasonNumber: number, episodeNumber: number) =>
    api.get<any>(`${BASE}/tv/${id(seriesId)}/season/${id(seasonNumber)}/episode/${id(episodeNumber)}`),
};

export default TmdbService;
