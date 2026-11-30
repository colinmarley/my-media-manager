import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn(), post: vi.fn(), delete: vi.fn() }));
vi.mock('@/service/api/apiClient', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/api/apiClient')>();
  return { ...actual, api };
});

import EpisodesTab from '@/app/titles/_components/detail/EpisodesTab';
import EpisodesSettingsTab from '@/app/settings/_components/EpisodesSettingsTab';
import { NotificationProvider } from '@/context/NotificationContext';
import { ApiError } from '@/service/api/apiClient';

const show = (ui: React.ReactElement) => render(<NotificationProvider>{ui}</NotificationProvider>);

const ep = (seasonNumber: number, episodeNumber: number, title: string, airDate: string | null, state: string, fileIds: string[] = []) => ({
  id: `e${seasonNumber}-${episodeNumber}`, seasonNumber, episodeNumber, title, airDate, runtime: 44, overview: null,
  hasFile: fileIds.length > 0, fileCount: fileIds.length, fileIds, state,
});

const EMPTY = {
  seriesId: 's1', title: 'Test Show', tmdbId: '100', imdbId: 'tt0100', hasIds: true, tmdbConfigured: true,
  syncedAt: null, seasons: [], totals: { episodes: 0, have: 0, missing: 0, upcoming: 0 },
};

const SYNCED = {
  ...EMPTY,
  syncedAt: '2026-11-29T10:00:00+00:00',
  totals: { episodes: 7, have: 4, missing: 1, upcoming: 2 },
  seasons: [
    { id: 'S0', seasonNumber: 0, name: 'Specials', airDate: null, episodeCount: 1, haveCount: 1, missingCount: 0, upcomingCount: 0,
      episodes: [ep(0, 1, 'Holiday Special', '2002-12-01', 'have', ['f3'])] },
    { id: 'S1', seasonNumber: 1, name: 'Season 1', airDate: null, episodeCount: 3, haveCount: 3, missingCount: 0, upcomingCount: 0,
      episodes: [ep(1, 1, 'Pilot', '2001-01-01', 'have', ['f0']), ep(1, 2, 'Second', '2001-01-08', 'have', ['f1']), ep(1, 3, 'Third', '2001-01-15', 'have', ['f1'])] },
    { id: 'S2', seasonNumber: 2, name: 'Season 2', airDate: null, episodeCount: 3, haveCount: 0, missingCount: 1, upcomingCount: 2,
      episodes: [ep(2, 1, 'Return', '2002-01-01', 'missing'), ep(2, 2, 'Next Year', '2099-01-01', 'upcoming'), ep(2, 3, 'Untitled', null, 'upcoming')] },
  ],
};

const SYNC_PATH = '/api/catalog/series/s1/episodes/sync';

describe('EpisodesTab', () => {
  beforeEach(() => Object.values(api).forEach((fn) => fn.mockReset()));

  it('lists seasons with have N of M and each episode state', async () => {
    api.get.mockResolvedValue(SYNCED);
    show(<EpisodesTab seriesId="s1" />);

    expect(await screen.findByText('Have 4 of 5 episodes · 1 missing · 2 not aired yet')).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledWith('/api/catalog/series/s1/episodes');
    expect(screen.getByRole('heading', { name: 'Specials' })).toBeInTheDocument();
    const season1 = screen.getByRole('button', { name: /Season 1/ });
    expect(within(season1).getByText('Have 3 of 3')).toBeInTheDocument();
    const season2 = screen.getByRole('button', { name: /Season 2/ });
    expect(within(season2).getByText('Have 0 of 1')).toBeInTheDocument();
    expect(within(season2).getByText('2 not aired yet')).toBeInTheDocument();

    fireEvent.click(season2);
    const table = await screen.findByRole('table', { name: 'Season 2 episodes' });
    const rows = within(table).getAllByRole('row').slice(1).map((row) => row.textContent);
    expect(rows).toEqual(['1Return2002-01-01Missing', '2Next Year2099-01-01Not aired yet', '3Untitled—No air date yet']);
    expect(screen.getByRole('button', { name: 'Refresh from TMDB' })).toBeEnabled();
  });

  it('fetches a show that was never fetched, then reloads', async () => {
    api.get.mockResolvedValueOnce(EMPTY).mockResolvedValueOnce(SYNCED);
    api.post.mockResolvedValue({ seriesId: 's1', status: 'synced', episodes: 7, added: 7, updated: 0, failedSeasons: [] });
    show(<EpisodesTab seriesId="s1" />);

    expect(await screen.findByText('Episodes not fetched yet')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Fetch from TMDB' }));

    await waitFor(() => expect(api.post).toHaveBeenCalledWith(SYNC_PATH, {}, 120000));
    expect(await screen.findByText('Fetched 7 episodes from TMDB. 7 new, 0 changed.')).toBeInTheDocument();
    expect(await screen.findByRole('button', { name: /Season 2/ })).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledTimes(2);
  });

  it('refreshes a fetched show and says which seasons failed', async () => {
    api.get.mockResolvedValue(SYNCED);
    api.post.mockResolvedValue({
      seriesId: 's1', status: 'synced', episodes: 7, added: 0, updated: 1,
      failedSeasons: [{ seasonNumber: 2, error: 'TMDB answered 503' }],
    });
    show(<EpisodesTab seriesId="s1" />);

    fireEvent.click(await screen.findByRole('button', { name: 'Refresh from TMDB' }));
    expect(await screen.findByText('Fetched from TMDB, but season 2 could not be fetched. Try again later.')).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledTimes(2);
  });

  it('shows the server message when the fetch fails or is skipped', async () => {
    api.get.mockResolvedValue(SYNCED);
    api.post.mockRejectedValueOnce(new ApiError(502, JSON.stringify({ detail: 'Could not fetch from TMDB: TMDB answered 500' })));
    show(<EpisodesTab seriesId="s1" />);

    fireEvent.click(await screen.findByRole('button', { name: 'Refresh from TMDB' }));
    expect(await screen.findByText('Could not fetch from TMDB: TMDB answered 500')).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledTimes(1);
  });

  it('shows why TMDB skipped the show', async () => {
    api.get.mockResolvedValue(SYNCED);
    api.post.mockResolvedValueOnce({ seriesId: 's1', status: 'skipped', reason: 'no_tmdb_match', message: "TMDB has no show for this series' IMDb ID." });
    show(<EpisodesTab seriesId="s1" />);
    fireEvent.click(await screen.findByRole('button', { name: 'Refresh from TMDB' }));
    expect(await screen.findByText("TMDB has no show for this series' IMDb ID.")).toBeInTheDocument();
  });

  it('points to Edit when the show has no TMDB or IMDb ID', async () => {
    api.get.mockResolvedValue({ ...EMPTY, tmdbId: null, imdbId: null, hasIds: false });
    const onEdit = vi.fn();
    show(<EpisodesTab seriesId="s1" onEdit={onEdit} />);

    expect(await screen.findByText('No TMDB or IMDb ID')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /TMDB/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
    expect(onEdit).toHaveBeenCalledTimes(1);
  });

  it('says when the server has no TMDB key, and when TMDB listed nothing', async () => {
    api.get.mockResolvedValue({ ...EMPTY, tmdbConfigured: false });
    const { unmount } = show(<EpisodesTab seriesId="s1" />);
    expect(await screen.findByText('No TMDB key is set on the server, so episodes cannot be fetched.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Fetch from TMDB' })).toBeDisabled();
    unmount();

    api.get.mockResolvedValue({ ...EMPTY, syncedAt: '2026-11-29T10:00:00+00:00' });
    show(<EpisodesTab seriesId="s1" />);
    expect(await screen.findByText('TMDB lists no episodes for this show')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Fetch again' })).toBeEnabled();
  });

  it('offers a retry when the episodes cannot be loaded', async () => {
    api.get.mockRejectedValueOnce(new Error('Could not reach backend service.')).mockResolvedValueOnce(SYNCED);
    show(<EpisodesTab seriesId="s1" />);
    expect(await screen.findByText('Could not reach backend service.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('button', { name: /Season 1/ })).toBeInTheDocument();
  });
});

const STATUS = {
  state: 'idle', total: 0, done: 0, synced: 0, skipped: 0, failed: 0, current: null,
  failures: [], skips: [], startedAt: null, finishedAt: null, error: null,
};

describe('EpisodesSettingsTab', () => {
  beforeEach(() => Object.values(api).forEach((fn) => fn.mockReset()));

  it('starts fetching all series and shows the progress', async () => {
    api.get.mockResolvedValue(STATUS);
    api.post.mockResolvedValue({ ...STATUS, state: 'running', total: 88, done: 3, current: 'Lost' });
    show(<EpisodesSettingsTab />);

    await waitFor(() => expect(api.get).toHaveBeenCalledWith('/api/catalog/episodes/sync-all/status'));
    fireEvent.click(screen.getByRole('button', { name: 'Fetch episodes for all series' }));

    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/catalog/episodes/sync-all', {}));
    expect(await screen.findByText('3 of 88 series · now: Lost')).toBeInTheDocument();
    expect(screen.getByRole('progressbar', { name: 'Fetching episodes' })).toHaveAttribute('aria-valuenow', '3');
    expect(screen.getByRole('button', { name: 'Fetching…' })).toBeDisabled();
  });

  it('shows the result of the last run with what was skipped and what failed', async () => {
    api.get.mockResolvedValue({
      ...STATUS, state: 'done', total: 3, done: 3, synced: 1, skipped: 1, failed: 1,
      failures: [{ seriesId: 'a', title: 'Alpha', error: 'TMDB refused the API key (401)' }],
      skips: [{ seriesId: 'b', title: 'Beta', reason: 'no_ids', message: 'This series has no TMDB or IMDb ID.' }],
    });
    show(<EpisodesSettingsTab />);

    expect(await screen.findByText(/Done\. 1 fetched, 1 skipped, 1 failed/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Skipped (1)' }));
    expect(within(await screen.findByRole('list', { name: 'Skipped' })).getByText('Beta')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Problems (1)' }));
    expect(await screen.findByText('TMDB refused the API key (401)')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Fetch episodes for all series' })).toBeEnabled();
  });

  it('says why a run could not start', async () => {
    api.get.mockResolvedValue(STATUS);
    api.post.mockRejectedValue(new ApiError(503, JSON.stringify({ detail: 'No TMDB key is set on the server, so episodes cannot be fetched.' })));
    show(<EpisodesSettingsTab />);
    await waitFor(() => expect(api.get).toHaveBeenCalled());
    fireEvent.click(screen.getByRole('button', { name: 'Fetch episodes for all series' }));
    expect(await screen.findByText('No TMDB key is set on the server, so episodes cannot be fetched.')).toBeInTheDocument();
  });
});
