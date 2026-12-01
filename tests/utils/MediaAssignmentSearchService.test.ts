import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/service/api/apiClient', () => ({
  api: {
    get: vi.fn(),
  },
}));

vi.mock('@/service/tmdb/TmdbService', () => ({
  default: { searchMovies: vi.fn(), searchTV: vi.fn() },
}));

vi.mock('@/service/omdb/OmdbService', () => ({
  searchByText: vi.fn(),
  retrieveMediaDataById: vi.fn(),
  retrieveMovieDataByTitle: vi.fn(),
  retrieveShowDataByTitle: vi.fn(),
}));

import MediaAssignmentSearchService from '@/service/library/MediaAssignmentSearchService';
import { api } from '@/service/api/apiClient';
import { retrieveMovieDataByTitle, searchByText } from '@/service/omdb/OmdbService';
import TmdbService from '@/service/tmdb/TmdbService';

describe('MediaAssignmentSearchService', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('falls back to exact OMDb title lookup for short searches with too many results', async () => {
    vi.mocked(api.get).mockResolvedValue([]);
    vi.mocked(searchByText).mockRejectedValue(new Error('Too many results.'));
    vi.mocked(retrieveMovieDataByTitle).mockResolvedValue({
      Title: 'It',
      Year: '2017',
      Type: 'movie',
      Poster: 'https://example.com/it.jpg',
      imdbID: 'tt1396484',
      Response: 'True',
    } as never);

    const results = await MediaAssignmentSearchService.combinedSearch('IT', 'movie');

    expect(results).toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          title: 'It',
          imdbId: 'tt1396484',
          source: 'omdb',
        }),
      ])
    );
  });

  it('returns more than ten catalog matches so additional results can be shown while scrolling', async () => {
    vi.mocked(api.get).mockResolvedValue(
      Array.from({ length: 15 }, (_, index) => ({
        id: `movie-${index + 1}`,
        title: `Matrix Variant ${index + 1}`,
        releaseDate: '1999-01-01',
      }))
    );
    vi.mocked(searchByText).mockResolvedValue([] as never);

    const results = await MediaAssignmentSearchService.searchCatalog('matrix', 'movie');

    expect(results).toHaveLength(15);
  });

  it('searches only the sources asked for, catalog first, leaving out what the catalog already has', async () => {
    vi.mocked(api.get).mockResolvedValue([
      { id: 'c1', title: 'Alien', releaseDate: '1979', externalIds: { imdbId: 'tt0078748', tmdbId: 348 } },
    ]);
    vi.mocked(searchByText).mockResolvedValue([
      { imdbID: 'tt0078748', Title: 'Alien', Year: '1979', Type: 'movie', Poster: 'N/A' },
      { imdbID: 'tt0090605', Title: 'Aliens', Year: '1986', Type: 'movie', Poster: 'N/A' },
    ] as never);
    vi.mocked(TmdbService.searchMovies).mockResolvedValue({
      results: [{ id: 348, title: 'Alien', release_date: '1979-05-25' }, { id: 679, title: 'Aliens', release_date: '1986-07-18' }],
    });

    const withOmdb = await MediaAssignmentSearchService.search('alien', 'movie', ['catalog', 'omdb']);
    expect(withOmdb.map((r) => `${r.source}:${r.id}`)).toEqual(['catalog:c1', 'omdb:tt0090605']);
    expect(searchByText).toHaveBeenCalledWith('alien', 'movie');
    expect(TmdbService.searchMovies).not.toHaveBeenCalled();

    const withTmdb = await MediaAssignmentSearchService.search('alien', 'movie', ['catalog', 'tmdb']);
    expect(withTmdb.map((r) => `${r.source}:${r.id}`)).toEqual(['catalog:c1', 'tmdb:tmdb-679']);

    vi.mocked(api.get).mockClear();
    const tmdbOnly = await MediaAssignmentSearchService.search('alien', 'movie', ['tmdb']);
    expect(tmdbOnly).toHaveLength(2);
    expect(api.get).not.toHaveBeenCalled();
  });

  it('reports a failed source with its message and keeps the results of the ones that answered', async () => {
    vi.mocked(api.get).mockResolvedValue([{ id: 'c1', title: 'Alien', releaseDate: '1979' }]);
    vi.mocked(searchByText).mockRejectedValue(new Error('OMDb API key is not configured on the server.'));

    const outcome = await MediaAssignmentSearchService.searchDetailed('alien', 'movie', ['catalog', 'omdb']);

    expect(outcome.results.map((r) => r.id)).toEqual(['c1']);
    expect(outcome.failures).toEqual([{ source: 'omdb', message: 'OMDb API key is not configured on the server.' }]);
  });

  it('reports no failures for an empty answer', async () => {
    vi.mocked(searchByText).mockResolvedValue([] as never);
    expect(await MediaAssignmentSearchService.searchDetailed('zzz', 'movie', ['omdb'])).toEqual({ results: [], failures: [] });
  });
});

