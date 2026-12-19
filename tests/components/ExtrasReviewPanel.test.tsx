import React from 'react';
import { act, render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { vi, describe, it, expect, beforeEach } from 'vitest';

import ExtrasReviewPanel from '../../src/app/inbox/_components/ExtrasReviewPanel';
import { clearTmdbSeriesCache } from '../../src/hooks/library/useTmdbSeriesEpisodes';
import { ApiError } from '../../src/service/api/apiClient';
import useExtrasReviewStore from '../../src/store/useExtrasReviewStore';
import { PendingExtra } from '../../src/types/library/ExtrasReview.type';

const listPendingMock = vi.fn();
const listCategoryInfoMock = vi.fn();
const updateMock = vi.fn();
const confirmManyMock = vi.fn();
const playbackInfoMock = vi.fn();
const seriesDetailsMock = vi.fn();
const seasonDetailsMock = vi.fn();

vi.mock('../../src/service/library/ExtrasReviewService', () => ({
  default: {
    listPending: (...args: unknown[]) => listPendingMock(...args),
    listCategoryInfo: (...args: unknown[]) => listCategoryInfoMock(...args),
    update: (...args: unknown[]) => updateMock(...args),
    confirmMany: (...args: unknown[]) => confirmManyMock(...args),
    contactSheetUrl: (id: string) => `/sheet/${id}`,
    playbackInfo: (...args: unknown[]) => playbackInfoMock(...args),
    previewUrl: (id: string, start = 0, audio = 0) => `/preview/${id}?start=${start}&audio=${audio}`,
  },
}));

vi.mock('../../src/service/tmdb/TmdbService', () => ({
  default: {
    getTVSeriesDetails: (...args: unknown[]) => seriesDetailsMock(...args),
    getSeasonDetails: (...args: unknown[]) => seasonDetailsMock(...args),
    findTVSeriesByImdbId: vi.fn(),
  },
}));

const SHOW = 'TV Shows/Burn Notice (2007) [imdbid-tt0810788]';

const held = (overrides: Partial<PendingExtra>): PendingExtra => ({
  id: 'q',
  queueItemId: 'q',
  assignmentId: null,
  mediaFileId: null,
  source: 'rip',
  confirmed: false,
  createdAt: null,
  kind: 'episode',
  mediaType: 'show',
  category: null,
  name: null,
  scope: null,
  season: 1,
  episode: null,
  episodeEnd: null,
  episodeTitle: null,
  holdReason: null,
  fileName: 'title.mkv',
  filePath: '/ingest/title.mkv',
  fileSize: 100_000_000,
  durationMs: 2_640_000,
  title: 'Burn Notice',
  year: 2007,
  imdbId: 'tt0810788',
  tmdbId: '2919',
  ripId: 'rip-1',
  discId: 'disc-1',
  discTitleIndex: 1,
  proposedPath: null,
  hasContactSheet: true,
  ...overrides,
});

const EP1 = held({
  id: 'e1', fileName: 'B1_t00.mkv', discTitleIndex: 1, episode: 1, episodeTitle: 'Pilot',
  proposedPath: `${SHOW}/Season 01/Burn Notice (2007) S01E01 - Pilot.mkv`,
  holdReason: 'Episodes from a TV disc wait for a check.',
});
const EP2 = held({
  id: 'e2', fileName: 'B1_t01.mkv', discTitleIndex: 2, episode: 1, episodeTitle: 'Pilot',
  proposedPath: `${SHOW}/Season 01/Burn Notice (2007) S01E01 - Pilot (2).mkv`,
});
const EXTRA = held({
  id: 'x9', fileName: 'B1_t08.mkv', discTitleIndex: 9, kind: 'extra', category: 'clip', scope: 'season', season: 1,
  durationMs: 189_000, proposedPath: `${SHOW}/Season 01/clips/Burn Notice (2007) 2.mkv`,
});

const LEGACY: PendingExtra = {
  id: 'old1',
  assignmentId: 'a1',
  mediaFileId: 'f1',
  category: null,
  source: 'inferred',
  confirmed: false,
  createdAt: null,
  fileName: 'Making Of.mkv',
  filePath: '/lib/Movie/Making Of.mkv',
  fileSize: 5,
};

const CATEGORY_INFO = [
  { category: 'deleted_scene', label: 'Deleted Scene', folder: 'deleted scenes' },
  { category: 'featurette', label: 'Featurette', folder: 'featurettes' },
  { category: 'clip', label: 'Clip', folder: 'clips' },
];

const rowOf = async (fileName: string) => (await screen.findByText(fileName)).closest('.MuiPaper-root') as HTMLElement;

const pick = async (row: HTMLElement, field: RegExp, option: string) => {
  fireEvent.mouseDown(within(row).getByRole('combobox', { name: field }));
  fireEvent.click(await screen.findByRole('option', { name: option }));
};

describe('ExtrasReviewPanel', () => {
  beforeEach(() => {
    useExtrasReviewStore.setState({
      items: [], loading: false, error: null, savingIds: new Set(), rowErrors: {},
      confirmingGroups: new Set(), groupNotices: {},
    });
    clearTmdbSeriesCache();
    listCategoryInfoMock.mockReset().mockResolvedValue(CATEGORY_INFO);
    listPendingMock.mockReset().mockResolvedValue([EP1, EP2, EXTRA, LEGACY]);
    updateMock.mockReset();
    confirmManyMock.mockReset();
    playbackInfoMock.mockReset().mockResolvedValue({ durationSeconds: 189, audioTracks: [] });
    seriesDetailsMock.mockReset().mockResolvedValue({
      seasons: [{ season_number: 0, name: 'Specials' }, { season_number: 1, name: 'Season 1' }, { season_number: 2, name: 'Season 2' }],
    });
    seasonDetailsMock.mockReset().mockResolvedValue({
      episodes: [
        { episode_number: 1, name: 'Pilot' },
        { episode_number: 2, name: 'Identity' },
        { episode_number: 3, name: 'Fight or Flight' },
      ],
    });
    // jsdom has no media playback; the player pauses and reloads its <video> to let go of a stream.
    vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});
    vi.spyOn(HTMLMediaElement.prototype, 'load').mockImplementation(() => {});
  });

  it('groups a rip under its title and shows an episode row with its episode and where it goes', async () => {
    render(<ExtrasReviewPanel />);
    const group = await screen.findByRole('region', { name: 'Burn Notice (2007)' });
    expect(within(group).getByText('3 titles from one disc, in disc order')).toBeInTheDocument();
    expect(within(group).getByRole('button', { name: 'Confirm all (3)' })).toBeEnabled();

    const row = await rowOf('B1_t00.mkv');
    expect(within(row).getByText('Disc title 1')).toBeInTheDocument();
    expect(within(row).getByText('Episodes from a TV disc wait for a check.')).toBeInTheDocument();
    expect(within(row).getByAltText('Twelve frames from B1_t00.mkv')).toHaveAttribute('src', '/sheet/e1');
    expect(await within(row).findByRole('combobox', { name: /^Episode/ })).toHaveTextContent('E01 - Pilot');
    // The folder is muted, the file name stands out.
    expect(within(row).getByText('Burn Notice (2007) S01E01 - Pilot.mkv', { selector: 'strong' })).toBeInTheDocument();
    expect(within(row).getByLabelText(`Will be filed as ${EP1.proposedPath}`)).toHaveTextContent(`${SHOW}/Season 01/`);
    expect(within(row).getByRole('button', { name: 'Confirm and file' })).toBeEnabled();
    expect(seriesDetailsMock).toHaveBeenCalledTimes(1);
    expect(seriesDetailsMock).toHaveBeenCalledWith(2919);
  });

  it('warns on both rows when two titles of the show have the same episode', async () => {
    render(<ExtrasReviewPanel />);
    expect(within(await rowOf('B1_t00.mkv')).getByText('Also assigned to disc title 2')).toBeInTheDocument();
    expect(within(await rowOf('B1_t01.mkv')).getByText('Also assigned to disc title 1')).toBeInTheDocument();
    expect(within(await rowOf('B1_t08.mkv')).queryByText(/Also assigned/)).not.toBeInTheDocument();
  });

  it('warns when an episode is already in the library, on its row and on the disc', async () => {
    const existing = `${SHOW}/Season 01/Burn Notice (2007) S01E01 Pilot.mkv`;
    listPendingMock.mockResolvedValue([{ ...EP1, existingCopies: [existing] }, { ...EP2, existingCopies: [] }, EXTRA]);
    render(<ExtrasReviewPanel />);

    const warning = (await within(await rowOf('B1_t00.mkv')).findByText(/already in the library/)).closest('[role="alert"]');
    expect(warning).toHaveTextContent('This episode is already in the library: Burn Notice (2007) S01E01 Pilot.mkv.');
    expect(warning).toHaveTextContent('Confirming keeps that file and adds this one as another copy beside it.');
    expect(within(await rowOf('B1_t01.mkv')).queryByText(/already in the library/)).not.toBeInTheDocument();

    const group = screen.getByRole('region', { name: 'Burn Notice (2007)' });
    expect(within(group).getByText('1 episode is already in the library')).toBeInTheDocument();
    // It is a warning, not a block.
    expect(within(await rowOf('B1_t00.mkv')).getByRole('button', { name: 'Confirm and file' })).toBeEnabled();
  });

  it('saves a picked episode at once with its name and shows the server\'s new path', async () => {
    updateMock.mockResolvedValue({
      ...EP2, episode: 2, episodeTitle: 'Identity', proposedPath: `${SHOW}/Season 01/Burn Notice (2007) S01E02 - Identity.mkv`,
    });
    render(<ExtrasReviewPanel />);
    const row = await rowOf('B1_t01.mkv');
    await within(row).findByText('E01 - Pilot');

    await pick(row, /^Episode/, 'E02 - Identity');
    expect(updateMock).toHaveBeenCalledWith('e2', { episode: 2, episodeTitle: 'Identity' });
    expect(await within(row).findByText('Burn Notice (2007) S01E02 - Identity.mkv', { selector: 'strong' })).toBeInTheDocument();
    expect(within(await rowOf('B1_t00.mkv')).queryByText(/Also assigned/)).not.toBeInTheDocument();
  });

  it('sets a double episode with "Through episode"', async () => {
    updateMock.mockResolvedValue({ ...EP1, episodeEnd: 2 });
    render(<ExtrasReviewPanel />);
    const row = await rowOf('B1_t00.mkv');
    await within(row).findByText('E01 - Pilot');
    await pick(row, /^Through episode/, 'E02 - Identity');
    expect(updateMock).toHaveBeenCalledWith('e1', { episodeEnd: 2 });
  });

  it('falls back to number fields when no episode list can be loaded', async () => {
    seriesDetailsMock.mockRejectedValue(new Error('TMDB is down'));
    updateMock.mockResolvedValue({ ...EP1, episode: 4 });
    render(<ExtrasReviewPanel />);
    const row = await rowOf('B1_t00.mkv');
    const episode = await within(row).findByRole('textbox', { name: 'Episode' });
    fireEvent.change(episode, { target: { value: '4' } });
    expect(updateMock).not.toHaveBeenCalled();
    fireEvent.blur(episode);
    expect(updateMock).toHaveBeenCalledWith('e1', { episode: 4, episodeTitle: null });
  });

  it('turns an episode into an extra, and an extra into an episode', async () => {
    updateMock.mockResolvedValueOnce({ ...EP2, kind: 'extra', category: 'featurette', scope: 'season' });
    render(<ExtrasReviewPanel />);
    const episodeRow = await rowOf('B1_t01.mkv');
    await pick(episodeRow, /^This is/, 'Featurette');
    expect(updateMock).toHaveBeenLastCalledWith('e2', { kind: 'extra', category: 'featurette' });
    expect(await within(episodeRow).findByRole('textbox', { name: 'Name' })).toBeInTheDocument();

    updateMock.mockResolvedValueOnce({ ...EXTRA, kind: 'episode', category: null, episode: null });
    const extraRow = await rowOf('B1_t08.mkv');
    await pick(extraRow, /^This is/, 'Episode');
    expect(updateMock).toHaveBeenLastCalledWith('x9', { kind: 'episode' });
    // An episode needs its number before it can be filed.
    await waitFor(() => expect(within(extraRow).getByRole('button', { name: 'Confirm and file' })).toBeDisabled());
  });

  it('saves an extra\'s name when the field is left or on Enter, not per keystroke', async () => {
    updateMock.mockImplementation((_id: string, changes: { name: string }) => Promise.resolve({
      ...EXTRA, name: changes.name || null, proposedPath: `${SHOW}/Season 01/clips/${changes.name || 'Burn Notice (2007) 2'}.mkv`,
    }));
    render(<ExtrasReviewPanel />);
    const row = await rowOf('B1_t08.mkv');
    const name = within(row).getByRole('textbox', { name: 'Name' });
    expect(name).toHaveAttribute('placeholder', 'Burn Notice (2007) 2');
    expect(within(row).getByText("Shown in Jellyfin as the extra's title")).toBeInTheDocument();

    fireEvent.change(name, { target: { value: 'Alternate opening' } });
    expect(updateMock).not.toHaveBeenCalled();
    fireEvent.blur(name);
    expect(updateMock).toHaveBeenCalledWith('x9', { name: 'Alternate opening' });
    expect(await within(row).findByText('Alternate opening.mkv', { selector: 'strong' })).toBeInTheDocument();

    fireEvent.change(name, { target: { value: 'Gag reel ' } });
    fireEvent.keyDown(name, { key: 'Enter' });
    expect(updateMock).toHaveBeenLastCalledWith('x9', { name: 'Gag reel' });
    expect(updateMock).toHaveBeenCalledTimes(2);
  });

  it('files a show\'s extra with the whole series or a season', async () => {
    updateMock.mockResolvedValue({ ...EXTRA, scope: 'series', proposedPath: `${SHOW}/clips/Burn Notice (2007) 2.mkv` });
    render(<ExtrasReviewPanel />);
    const row = await rowOf('B1_t08.mkv');
    fireEvent.mouseDown(within(row).getByRole('combobox', { name: /^Belongs to/ }));
    expect((await screen.findAllByRole('option')).map((o) => o.textContent)).toEqual(['Whole series', 'Season 1', 'Season 2']);
    fireEvent.click(screen.getByRole('option', { name: 'Whole series' }));
    expect(updateMock).toHaveBeenCalledWith('x9', { scope: 'series' });
    expect(await within(row).findByLabelText(`Will be filed as ${SHOW}/clips/Burn Notice (2007) 2.mkv`)).toBeInTheDocument();
  });

  it('offers only the extra types for a movie, with no place to choose', async () => {
    const movieExtra = held({
      id: 'm1', fileName: 'HEAT_t03.mkv', mediaType: 'movie', kind: 'extra', category: 'featurette', season: null,
      title: 'Heat', year: 1995, tmdbId: '949', ripId: 'rip-2', proposedPath: 'Movies/Heat (1995)/featurettes/Heat (1995) 1.mkv',
    });
    listPendingMock.mockResolvedValue([movieExtra]);
    render(<ExtrasReviewPanel />);
    const row = await rowOf('HEAT_t03.mkv');
    fireEvent.mouseDown(within(row).getByRole('combobox', { name: /^This is/ }));
    const options = (await screen.findAllByRole('option')).map((o) => o.textContent);
    expect(options).not.toContain('Episode');
    expect(options).toContain('Deleted Scene');
    expect(within(row).queryByRole('combobox', { name: /^Belongs to/ })).not.toBeInTheDocument();
    expect(seriesDetailsMock).not.toHaveBeenCalled();
  });

  it('confirms a whole disc and keeps the titles that could not be filed, with the reason', async () => {
    confirmManyMock.mockResolvedValue({
      results: [
        { id: 'e1', ok: true, queueStatus: 'completed', error: null, proposedPath: EP1.proposedPath },
        { id: 'e2', ok: false, queueStatus: 'failed', error: 'A file with that name is already there.', proposedPath: EP2.proposedPath },
        { id: 'x9', ok: true, queueStatus: 'completed', error: null, proposedPath: EXTRA.proposedPath },
      ],
    });
    render(<ExtrasReviewPanel />);
    const group = await screen.findByRole('region', { name: 'Burn Notice (2007)' });
    fireEvent.click(within(group).getByRole('button', { name: 'Confirm all (3)' }));

    expect(confirmManyMock).toHaveBeenCalledWith(['e1', 'e2', 'x9']);
    expect(await within(group).findByText(/Filed 2 titles\. 1 title could not be filed/)).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText('B1_t00.mkv')).not.toBeInTheDocument());
    expect(screen.queryByText('B1_t08.mkv')).not.toBeInTheDocument();
    const failed = await rowOf('B1_t01.mkv');
    expect(within(failed).getByText('Could not be filed: A file with that name is already there.')).toBeInTheDocument();
    expect(within(group).getByRole('button', { name: 'Confirm all (1)' })).toBeEnabled();
  });

  it('drops a title that was filed elsewhere meanwhile instead of showing it as a failure', async () => {
    confirmManyMock.mockResolvedValue({
      results: [
        { id: 'e1', ok: true, queueStatus: 'completed', error: null, proposedPath: EP1.proposedPath },
        { id: 'e2', ok: false, queueStatus: null, error: 'Not waiting in review', proposedPath: null },
        { id: 'x9', ok: true, queueStatus: 'completed', error: null, proposedPath: EXTRA.proposedPath },
      ],
    });
    render(<ExtrasReviewPanel />);
    const group = await screen.findByRole('region', { name: 'Burn Notice (2007)' });
    listPendingMock.mockResolvedValue([LEGACY]);
    fireEvent.click(within(group).getByRole('button', { name: 'Confirm all (3)' }));
    expect(await screen.findByText('Filed 2 titles.')).toBeInTheDocument();
    expect(screen.queryByText('B1_t01.mkv')).not.toBeInTheDocument();
    expect(screen.queryByText(/Could not be filed/)).not.toBeInTheDocument();
    await waitFor(() => expect(listPendingMock).toHaveBeenCalledTimes(2));
  });

  it('confirms one title and drops it from the list', async () => {
    updateMock.mockResolvedValue({ ...EXTRA, confirmed: true, queueStatus: 'completed' });
    render(<ExtrasReviewPanel />);
    const row = await rowOf('B1_t08.mkv');
    fireEvent.click(within(row).getByRole('button', { name: 'Confirm and file' }));
    await waitFor(() => expect(screen.queryByText('B1_t08.mkv')).not.toBeInTheDocument());
    expect(updateMock).toHaveBeenCalledWith('x9', { confirmed: true });
  });

  it('keeps a title that could not be filed and says why', async () => {
    updateMock.mockResolvedValue({ ...EXTRA, confirmed: true, queueStatus: 'failed', error: 'target exists' });
    render(<ExtrasReviewPanel />);
    const row = await rowOf('B1_t08.mkv');
    fireEvent.click(within(row).getByRole('button', { name: 'Confirm and file' }));
    expect(await within(row).findByText('Could not be filed: target exists')).toBeInTheDocument();
    expect(screen.getByText('B1_t08.mkv')).toBeInTheDocument();
  });

  it('shows the server\'s sentence when a change is refused, and puts the old value back', async () => {
    updateMock.mockRejectedValue(new ApiError(400, JSON.stringify({ detail: 'Season 9 is not a season of this show.' })));
    render(<ExtrasReviewPanel />);
    const row = await rowOf('B1_t08.mkv');
    await pick(row, /^This is/, 'Deleted Scene');
    expect(await within(row).findByText('Not saved: Season 9 is not a season of this show.')).toBeInTheDocument();
    expect(within(row).getByRole('combobox', { name: /^This is/ })).toHaveTextContent('Clip');
  });

  it('drops a title that was filed elsewhere meanwhile and reads the list again', async () => {
    updateMock.mockRejectedValue(new ApiError(404, JSON.stringify({ detail: 'Not found' })));
    render(<ExtrasReviewPanel />);
    const row = await rowOf('B1_t08.mkv');
    listPendingMock.mockResolvedValue([EP1, EP2, LEGACY]);
    await pick(row, /^This is/, 'Deleted Scene');
    await waitFor(() => expect(screen.queryByText('B1_t08.mkv')).not.toBeInTheDocument());
    expect(listPendingMock).toHaveBeenCalledTimes(2);
  });

  it('keeps the simple type pick for an older extra row and saves it only on Confirm', async () => {
    updateMock.mockResolvedValue({ ...LEGACY, category: 'featurette', confirmed: true });
    render(<ExtrasReviewPanel />);
    const legacy = await rowOf('Making Of.mkv');
    expect(within(legacy).getByRole('button', { name: 'Confirm' })).toBeDisabled();
    expect(within(legacy).queryByRole('button', { name: 'Play' })).not.toBeInTheDocument();
    await pick(legacy, /^Type of extra/, 'Featurette');
    expect(updateMock).not.toHaveBeenCalled();
    fireEvent.click(within(legacy).getByRole('button', { name: 'Confirm' }));
    expect(updateMock).toHaveBeenCalledWith('old1', { category: 'featurette', confirmed: true });
    await waitFor(() => expect(screen.queryByText('Making Of.mkv')).not.toBeInTheDocument());
  });

  it('uses the app\'s own list of types when the server\'s cannot be read', async () => {
    listCategoryInfoMock.mockRejectedValue(new Error('no route'));
    render(<ExtrasReviewPanel />);
    const row = await rowOf('B1_t08.mkv');
    fireEvent.mouseDown(within(row).getByRole('combobox', { name: /^This is/ }));
    expect(await screen.findByRole('option', { name: 'Behind the Scenes' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Blooper' })).toBeInTheDocument();
  });

  it('says what waits here when nothing does', async () => {
    listPendingMock.mockResolvedValue([]);
    render(<ExtrasReviewPanel />);
    expect(await screen.findByText('Nothing to confirm')).toBeInTheDocument();
  });

  it('plays a held title from the start and closes the player', async () => {
    render(<ExtrasReviewPanel />);
    const row = await rowOf('B1_t08.mkv');

    fireEvent.click(within(row).getByRole('button', { name: 'Play' }));
    await act(async () => {}); // the player's track lookup
    const video = within(row).getByLabelText('Playing B1_t08.mkv');
    expect(video).toHaveAttribute('src', '/preview/x9?start=0&audio=0');
    expect(playbackInfoMock).toHaveBeenCalledWith('x9');
    expect(within(row).getByRole('slider', { name: 'Jump to' })).toBeInTheDocument();

    fireEvent.click(within(row).getByRole('button', { name: 'Close player' }));
    expect(within(row).queryByLabelText('Playing B1_t08.mkv')).not.toBeInTheDocument();
  });

  it('plays from the moment of a frame clicked on the contact sheet', async () => {
    render(<ExtrasReviewPanel />);
    const row = await rowOf('B1_t08.mkv');
    fireEvent.load(within(row).getByAltText('Twelve frames from B1_t08.mkv'));

    // 189 s over twelve frames is one every 15.75 s: the fifth is at 63 s.
    fireEvent.click(within(row).getByRole('button', { name: 'Play from 1:03' }));
    await act(async () => {});
    expect(within(row).getByLabelText('Playing B1_t08.mkv')).toHaveAttribute('src', '/preview/x9?start=63&audio=0');
  });

  it('switches to another audio track, such as a commentary', async () => {
    playbackInfoMock.mockResolvedValue({
      durationSeconds: 189,
      audioTracks: [
        { index: 0, codec: 'ac3', channels: 6, language: 'eng', title: null, default: true, commentary: false },
        { index: 1, codec: 'ac3', channels: 2, language: 'eng', title: 'Director', default: false, commentary: true },
      ],
    });
    render(<ExtrasReviewPanel />);
    const row = await rowOf('B1_t08.mkv');
    fireEvent.click(within(row).getByRole('button', { name: 'Play' }));

    fireEvent.mouseDown(await within(row).findByRole('combobox', { name: 'Audio' }));
    fireEvent.click(await screen.findByRole('option', { name: 'Track 2 · Director · Commentary · eng · 2ch · ac3' }));
    expect(within(row).getByLabelText('Playing B1_t08.mkv')).toHaveAttribute('src', '/preview/x9?start=0&audio=1');
  });
});
