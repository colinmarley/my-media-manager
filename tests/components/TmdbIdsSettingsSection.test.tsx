/**
 * Settings > Metadata: filling in missing TMDB IDs. The api wrapper is stubbed: the count
 * first, starting and stopping a run, and picking or typing an ID for an undecided title.
 */
import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const get = vi.fn();
const post = vi.fn();
vi.mock('@/service/api/apiClient', async () => {
  const actual = await vi.importActual<typeof import('../../src/service/api/apiClient')>(
    '../../src/service/api/apiClient',
  );
  return {
    ...actual,
    api: { ...actual.api, get: (...args: unknown[]) => get(...args), post: (...args: unknown[]) => post(...args) },
  };
});

import TmdbIdsSettingsSection from '../../src/app/settings/_components/TmdbIdsSettingsSection';
import { ApiError } from '../../src/service/api/apiClient';
import {
  candidateLabel, previewSummary, runSummary, tmdbUrl,
  type TmdbIdResults, type TmdbIdsPreview, type TmdbIdsRun,
} from '../../src/service/library/TmdbIdsService';

const PREVIEW: TmdbIdsPreview = {
  missing: 944, movies: 930, series: 14, toCheck: 943, fromRecord: 3, byImdb: 900, byTitle: 40,
  withoutYear: 2, leftForPerson: 1, tmdbConfigured: true,
};

const run = (overrides: Partial<TmdbIdsRun> = {}): TmdbIdsRun => ({
  state: 'idle', total: 0, done: 0, filled: 0, copied: 0, undecided: 0, notFound: 0, failed: 0,
  alreadySet: 0, skippedEarlier: 0, retry: false, current: null, startedAt: null, finishedAt: null,
  error: null, ...overrides,
});

const RESULTS: TmdbIdResults = {
  saved: [{
    kind: 'movie', id: 'm1', title: 'Heat', year: 1995, imdbId: 'tt0113277', outcome: 'filled', method: 'imdb',
    tmdbId: '949', candidates: [], reason: null, at: '2026-11-30T10:00:00Z',
  }],
  forPerson: [{
    kind: 'movie', id: 'm2', title: 'Solaris', year: 2002, imdbId: null, outcome: 'undecided', method: 'search',
    tmdbId: null, reason: 'More than one TMDB entry has this title and year.', at: '2026-11-30T10:00:00Z',
    candidates: [
      { tmdbId: '2103', title: 'Solaris', originalTitle: null, year: 2002, overview: 'A psychologist is sent to a station.' },
      { tmdbId: '777', title: 'Solaris', originalTitle: 'Солярис', year: 2002, overview: null },
    ],
  }],
  other: [],
};

function answer(status: TmdbIdsRun, preview = PREVIEW, results = RESULTS) {
  get.mockImplementation((path: string) => {
    if (path.endsWith('/preview')) return Promise.resolve(preview);
    if (path.endsWith('/results')) return Promise.resolve(results);
    return Promise.resolve(status);
  });
}

describe('TMDB ID wording', () => {
  it('says what a run would do before it starts', () => {
    expect(previewSummary(PREVIEW)).toBe(
      '930 movies and 14 series have no TMDB ID. A run would check 943 (3 already named in their record, '
      + '900 by IMDb ID, 40 by title and year). 1 from an earlier run are waiting for you below.',
    );
    expect(previewSummary({ ...PREVIEW, missing: 0 })).toBe('Every movie and series has a TMDB ID.');
  });

  it('sums up a run and names a candidate', () => {
    expect(runSummary(run({ done: 10, total: 20, filled: 6, copied: 1, undecided: 2, notFound: 1, failed: 1 })))
      .toBe('10 of 20 titles checked: 7 filled in, 3 left for you, 1 could not be looked up.');
    expect(candidateLabel(RESULTS.forPerson[0].candidates[1])).toBe('Solaris (2002), originally Солярис');
    expect(tmdbUrl('series', '1419')).toBe('https://www.themoviedb.org/tv/1419');
  });
});

describe('Missing TMDB IDs section', () => {
  beforeEach(() => {
    get.mockReset();
    post.mockReset();
    answer(run());
  });

  it('shows the count and the titles filled in and left for you', async () => {
    render(<TmdbIdsSettingsSection />);
    expect(await screen.findByText(/930 movies and 14 series have no TMDB ID/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Fill in TMDB IDs' })).toBeEnabled();
    expect(screen.getByText('Filled in (1)')).toBeInTheDocument();
    const left = screen.getByRole('list', { name: 'Left for you' });
    expect(within(left).getByText('More than one TMDB entry has this title and year.')).toBeInTheDocument();
    expect(within(left).getByRole('link', { name: 'TMDB 2103' })).toHaveAttribute('href', 'https://www.themoviedb.org/movie/2103');
  });

  it('starts a run, shows its progress and can stop it', async () => {
    render(<TmdbIdsSettingsSection />);
    const running = run({ state: 'running', total: 943, done: 10, filled: 8, current: 'Brazil' });
    post.mockResolvedValueOnce(running);
    answer(running);
    fireEvent.click(await screen.findByRole('button', { name: 'Fill in TMDB IDs' }));
    await waitFor(() => expect(post).toHaveBeenCalledWith('/api/catalog/tmdb-ids/backfill', { retry: false }));
    expect(await screen.findByText(/10 of 943 titles checked: 8 filled in/)).toBeInTheDocument();
    expect(screen.getByText(/Now: Brazil/)).toBeInTheDocument();

    post.mockResolvedValueOnce(run({ state: 'running', total: 943, done: 11 }));
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
    await waitFor(() => expect(post).toHaveBeenCalledWith('/api/catalog/tmdb-ids/backfill/stop', {}));
  });

  it('saves a picked candidate or a typed ID', async () => {
    post.mockResolvedValue({ ...RESULTS.forPerson[0], outcome: 'chosen', tmdbId: '2103' });
    render(<TmdbIdsSettingsSection />);
    fireEvent.click(await screen.findByRole('button', { name: 'Use Solaris (2002) for Solaris' }));
    await waitFor(() => expect(post).toHaveBeenCalledWith(
      '/api/catalog/tmdb-ids/results/movie/m2/choose', { tmdbId: '2103' },
    ));

    fireEvent.change(screen.getByLabelText('TMDB ID for Solaris'), { target: { value: ' 593 ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(post).toHaveBeenCalledWith(
      '/api/catalog/tmdb-ids/results/movie/m2/choose', { tmdbId: '593' },
    ));
  });

  it('shows why a pick was refused', async () => {
    post.mockRejectedValue(new ApiError(409, JSON.stringify({ detail: 'It has a TMDB ID already, which was kept.' })));
    render(<TmdbIdsSettingsSection />);
    fireEvent.click(await screen.findByRole('button', { name: 'Use Solaris (2002) for Solaris' }));
    expect(await screen.findByText('It has a TMDB ID already, which was kept.')).toBeInTheDocument();
  });

  it('cannot start without a TMDB key on the server', async () => {
    answer(run(), { ...PREVIEW, tmdbConfigured: false });
    render(<TmdbIdsSettingsSection />);
    expect(await screen.findByText(/No TMDB key is set on the server/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Fill in TMDB IDs' })).toBeDisabled();
  });
});
