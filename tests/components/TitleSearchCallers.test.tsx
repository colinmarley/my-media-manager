/** What the callers of TitleSearch turn a pick into. */
import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

// The component calls searchDetailed; it answers with whatever `search` is set to, and no failures.
const searchService = vi.hoisted(() => {
  const service = { search: vi.fn(), lookupImdbId: vi.fn(), searchDetailed: vi.fn() };
  service.searchDetailed.mockImplementation(async (...args: unknown[]) => ({
    results: await service.search(...args),
    failures: [],
  }));
  return service;
});
vi.mock('@/service/library/MediaAssignmentSearchService', () => ({ default: searchService }));
vi.mock('@/service/omdb/OmdbService', () => ({
  retrieveEpisodeData: vi.fn().mockResolvedValue({ Title: 'Pilot' }),
  retrieveMediaDataById: vi.fn(), retrieveMovieDataByTitle: vi.fn(), retrieveShowDataByTitle: vi.fn(),
}));

import MovieSearchDialog from '@/app/tape/_components/MovieSearchDialog';
import TvShowSearchDialog from '@/app/tape/_components/TvShowSearchDialog';
import { toExternalSearchResult } from '@/service/library/LibraryMetadataImportService';
import type { SearchResult } from '@/service/library/MediaAssignmentSearchService';

const omdb = (over: Partial<SearchResult> = {}): SearchResult => ({
  id: 'tt0078748', title: 'Alien', year: '1979', type: 'movie', poster: 'https://example.test/p.jpg',
  imdbId: 'tt0078748', source: 'omdb',
  data: { Title: 'Alien', Year: '1979', Type: 'movie', imdbID: 'tt0078748', Poster: 'https://example.test/p.jpg' },
  ...over,
});

describe('tape dialogs', () => {
  it('assigns the picked movie, searching OMDb only', async () => {
    searchService.search.mockResolvedValue([omdb()]);
    const onAssign = vi.fn();
    render(<MovieSearchDialog open fileName="tape1.mp4" onClose={vi.fn()} onAssign={onAssign} />);

    fireEvent.change(screen.getByLabelText('Search by title'), { target: { value: 'alien' } });
    fireEvent.keyDown(screen.getByLabelText('Search by title'), { key: 'Enter' });
    fireEvent.click(await screen.findByRole('option', { name: /Alien/ }));

    expect(searchService.search).toHaveBeenCalledWith('alien', 'movie', ['omdb']);
    expect(screen.getByText('Alien (1979)/Alien (1979).mp4')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Assign' }));
    expect(onAssign).toHaveBeenCalledWith({
      imdbId: 'tt0078748', title: 'Alien', year: 1979, poster: 'https://example.test/p.jpg',
    });
  });

  it('assigns an episode of the picked series', async () => {
    searchService.search.mockResolvedValue([omdb({ id: 'tt1', imdbId: 'tt1', title: 'Lost', year: '2004', type: 'series', poster: 'N/A' })]);
    const onAssign = vi.fn();
    render(<TvShowSearchDialog open fileName="tape2.mp4" onClose={vi.fn()} onAssign={onAssign} />);

    fireEvent.change(screen.getByLabelText('Search series'), { target: { value: 'lost' } });
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    fireEvent.click(await screen.findByRole('option', { name: /Lost/ }));
    fireEvent.change(screen.getByLabelText('Season'), { target: { value: '1' } });
    fireEvent.change(screen.getByLabelText('Episode'), { target: { value: '1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Load Episode' }));
    await screen.findByText('Pilot');
    fireEvent.click(screen.getByRole('button', { name: 'Assign' }));

    expect(onAssign).toHaveBeenCalledWith(expect.objectContaining({
      seriesImdbId: 'tt1', seriesTitle: 'Lost', seriesYear: 2004, seasonNumber: 1, episodeNumber: 1,
      episodeTitle: 'Pilot', poster: undefined,
    }));
  });
});

describe('Titles page pick', () => {
  it('turns an OMDb pick into the shape the save takes, with the searched-for type', () => {
    expect(toExternalSearchResult(omdb({ data: { ...omdb().data, Type: 'game' } }), 'movie')).toMatchObject({
      source: 'omdb', mediaType: 'movie', title: 'Alien', year: 1979, imdbId: 'tt0078748',
    });
  });

  it('turns a TMDB pick into one with its TMDB id and full-size poster', () => {
    const tmdb = omdb({
      id: 'tmdb-1396', source: 'tmdb', imdbId: '', type: 'series',
      data: { id: 1396, name: 'Breaking Bad', first_air_date: '2008-01-20', poster_path: '/bb.jpg' },
    });
    expect(toExternalSearchResult(tmdb, 'series')).toMatchObject({
      source: 'tmdb', mediaType: 'series', title: 'Breaking Bad', year: 2008, tmdbId: 1396,
      posterUrl: 'https://image.tmdb.org/t/p/w500/bb.jpg',
    });
  });
});
