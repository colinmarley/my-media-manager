/**
 * OmdbService and TmdbService go through the backend's /api/metadata-search routes (same origin,
 * with the session cookie) and never put a key in the address.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  retrieveEpisodeData, retrieveMediaDataById, retrieveMovieDataByTitle, retrieveShowDataByTitle, searchByText,
} from '@/service/omdb/OmdbService';
import TmdbService from '@/service/tmdb/TmdbService';

function mockFetch(body: unknown, status = 200) {
  return vi.spyOn(global, 'fetch').mockResolvedValue({
    ok: status < 400,
    status,
    json: async () => body,
    text: async () => JSON.stringify(body),
  } as Response);
}

const calledUrl = (fetchMock: ReturnType<typeof mockFetch>, call = 0) => String(fetchMock.mock.calls[call][0]);

const query = (url: string) => Object.fromEntries(new URL(url, 'http://web.test').searchParams.entries());

describe('OmdbService through the backend', () => {
  beforeEach(() => vi.restoreAllMocks());
  afterEach(() => vi.restoreAllMocks());

  it('searches with s= and type=, and returns OMDb\'s Search list', async () => {
    const fetchMock = mockFetch({ Response: 'True', Search: [{ Title: 'Heat', imdbID: 'tt0113277' }] });
    await expect(searchByText('Heat', 'movie')).resolves.toEqual([{ Title: 'Heat', imdbID: 'tt0113277' }]);
    const url = calledUrl(fetchMock);
    expect(url.startsWith('/api/backend/api/metadata-search/omdb/query?')).toBe(true);
    expect(query(url)).toEqual({ s: 'Heat', type: 'movie' });
    expect((fetchMock.mock.calls[0][1] as RequestInit).credentials).toBe('include');
  });

  it('a search with no match is an empty list', async () => {
    mockFetch({ Response: 'False', Error: 'Movie not found!' });
    await expect(searchByText('zzz')).resolves.toEqual([]);
  });

  it('looks up a title or an id with the full plot', async () => {
    const fetchMock = mockFetch({ Response: 'True', Title: 'Heat' });
    await retrieveMovieDataByTitle('Heat');
    await retrieveShowDataByTitle('Lost');
    await retrieveMediaDataById('tt0113277');
    expect(query(calledUrl(fetchMock, 0))).toEqual({ t: 'Heat', type: 'movie', plot: 'full' });
    expect(query(calledUrl(fetchMock, 1))).toEqual({ t: 'Lost', type: 'series', plot: 'full' });
    expect(query(calledUrl(fetchMock, 2))).toEqual({ i: 'tt0113277', plot: 'full' });
  });

  it('asks for one episode by season and episode number', async () => {
    const fetchMock = mockFetch({ Response: 'True', Title: 'Pilot' });
    await retrieveEpisodeData('tt0411008', 1, 2);
    expect(query(calledUrl(fetchMock))).toEqual({ i: 'tt0411008', season: '1', episode: '2' });
  });

  it('OMDb\'s own "not found" becomes the error', async () => {
    mockFetch({ Response: 'False', Error: 'Movie not found!' });
    await expect(retrieveMovieDataByTitle('zzz')).rejects.toThrow('Movie not found!');
  });

  it('the server\'s sentence is the error when the lookup fails', async () => {
    mockFetch({ detail: 'OMDb API key is not configured on the server.' }, 503);
    await expect(retrieveMediaDataById('tt0113277')).rejects.toThrow('OMDb API key is not configured on the server.');
  });
});

describe('TmdbService through the backend', () => {
  beforeEach(() => vi.restoreAllMocks());
  afterEach(() => vi.restoreAllMocks());

  it.each([
    ['searchMovies', () => TmdbService.searchMovies('Heat & Dust'), '/api/metadata-search/tmdb/search/movie?query=Heat%20%26%20Dust'],
    ['searchTV', () => TmdbService.searchTV('Lost'), '/api/metadata-search/tmdb/search/tv?query=Lost'],
    ['getMovieDetails', () => TmdbService.getMovieDetails(949), '/api/metadata-search/tmdb/movie/949'],
    ['getTVSeriesDetails', () => TmdbService.getTVSeriesDetails(1399), '/api/metadata-search/tmdb/tv/1399'],
    ['getTVSeriesExternalIds', () => TmdbService.getTVSeriesExternalIds(1399), '/api/metadata-search/tmdb/tv/1399/external_ids'],
    ['getSeasonDetails', () => TmdbService.getSeasonDetails(1399, 2), '/api/metadata-search/tmdb/tv/1399/season/2'],
    ['getEpisodeDetails', () => TmdbService.getEpisodeDetails(1399, 2, 3), '/api/metadata-search/tmdb/tv/1399/season/2/episode/3'],
  ])('%s calls the backend route and returns TMDB\'s reply', async (_name, call, path) => {
    const fetchMock = mockFetch({ id: 1, results: [] });
    await expect(call()).resolves.toEqual({ id: 1, results: [] });
    const url = calledUrl(fetchMock);
    expect(url).toBe(`/api/backend${path}`);
    expect(url).not.toMatch(/api_?key/i);
  });

  it('findTVSeriesByImdbId returns the first TV result', async () => {
    const fetchMock = mockFetch({ tv_results: [{ id: 1399 }, { id: 2 }] });
    await expect(TmdbService.findTVSeriesByImdbId('tt0944947')).resolves.toEqual({ id: 1399 });
    expect(calledUrl(fetchMock)).toBe('/api/backend/api/metadata-search/tmdb/find/tt0944947');
  });

  it('a non-numeric id never reaches the address', async () => {
    const fetchMock = mockFetch({});
    expect(() => TmdbService.getMovieDetails(Number.NaN)).toThrow('Not a valid TMDB ID.');
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('the server\'s sentence is the error', async () => {
    mockFetch({ detail: 'TMDB API key is not configured on the server.' }, 503);
    await expect(TmdbService.searchTV('Lost')).rejects.toThrow('TMDB API key is not configured on the server.');
  });
});
