import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('next/link', () => ({
  default: React.forwardRef<HTMLAnchorElement, any>(({ href, children, ...rest }, ref) => (
    <a ref={ref} href={typeof href === 'string' ? href : href.pathname} {...rest}>{children}</a>
  )),
}));

const route = vi.hoisted(() => ({ params: { id: 'box' } as Record<string, string> }));
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), useParams: () => route.params }));

const api = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn(), post: vi.fn(), delete: vi.fn() }));
vi.mock('@/service/api/apiClient', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/api/apiClient')>();
  return { ...actual, api };
});

import { ApiError } from '@/service/api/apiClient';
import ReleaseCoverageList from '@/app/discs/_components/ReleaseCoverageList';
import SuggestedFilesPanel from '@/app/discs/_components/SuggestedFilesPanel';
import ReleasePage from '@/app/discs/sets/[id]/page';
import { NotificationProvider } from '@/context/NotificationContext';
import {
  isIncomplete, progressLabel, releaseSummary, ReleaseCoverage, sortByGap, targetLabel,
} from '@/service/catalog/ReleaseCoverageService';

const show = (ui: React.ReactElement) => render(<NotificationProvider>{ui}</NotificationProvider>);

const COVERAGE = '/api/catalog/coverage?per_release=true';

const seasonContent = (have: number, expected: number | null, season = 1) => ({
  mediaType: 'series' as const, mediaId: 'tv1', title: 'Friends', seasonNumber: season, episodeStart: null, episodeEnd: null,
  have, expected, satisfied: expected ? have >= expected : have > 0, missing: expected ? Math.max(expected - have, 0) : null,
});
const movieContent = (have: number, title = 'Alien') => ({
  mediaType: 'movie' as const, mediaId: title, title, seasonNumber: null, episodeStart: null, episodeEnd: null,
  have, expected: 1, satisfied: have > 0, missing: have ? 0 : 1,
});

function row(id: string, extra: Partial<ReleaseCoverage> = {}): ReleaseCoverage {
  return {
    id, title: id, edition: null, packaging: 'case', expectedDiscCount: null, state: 'complete', discCount: 1,
    unrippedDiscCount: 0, skippedDiscCount: 0, incompleteSet: false, linkedFileCount: 1, missing: 0, unknownTargets: 0,
    candidates: 0, preselected: 0, contents: [], ...extra,
  };
}

const friends = row('Friends: Season 1', {
  packaging: 'box_set', state: 'partial', discCount: 4, linkedFileCount: 18, missing: 4,
  candidates: 3, preselected: 3, contents: [seasonContent(18, 22)],
});
const alien = row('Alien', { state: 'complete', contents: [movieContent(1)] });
const heat = row('Heat', { state: 'none', linkedFileCount: 0, missing: 1, contents: [movieContent(0, 'Heat')] });

const coverage = (perRelease: ReleaseCoverage[]) => ({
  releases: { total: perRelease.length, complete: 0, partial: 0, none: 0, skipped: 0, loose: 0, incompleteSets: 0 },
  perRelease,
});

const file = (id: string, extra: Record<string, unknown> = {}) => ({
  id, fileName: `${id}.mkv`, relativePath: `Friends/${id}.mkv`, fileSize: 1_000_000_000, role: 'episode',
  seasonNumber: 1, episodeNumber: Number(id.replace(/\D/g, '')) || 1, episodeEndNumber: null,
  width: 720, height: 480, resolutionCategory: 'SD', fit: 'fits', preselected: true, ...extra,
});

const suggestions = (files: ReturnType<typeof file>[], have = 18, expected = 22) => ({
  releaseId: 'box', state: 'partial', formats: ['DVD'],
  groups: [{ ...seasonContent(have, expected), files }],
});

describe('coverage wording and order', () => {
  it('says what a box set should give you', () => {
    expect(releaseSummary(friends)).toBe('Should give you 22 episodes, you have 18.');
    expect(releaseSummary(heat)).toBe('Should give you 1 movie, you have 0.');
    expect(releaseSummary(row('Mystery', { state: 'none', linkedFileCount: 0 })))
      .toBe('It does not say what is on it, so no files can be matched yet.');
    expect(releaseSummary(row('Lost', { state: 'partial', unknownTargets: 1, contents: [seasonContent(5, null)] })))
      .toBe('1 show without a known episode count.');
    expect(targetLabel(seasonContent(1, 2, 3))).toBe('Friends, season 3');
    expect(targetLabel({ ...seasonContent(1, 2, 3), episodeStart: 7, episodeEnd: 12 })).toBe('Friends, season 3, episodes 7-12');
    expect(progressLabel(seasonContent(18, 22))).toBe('18 of 22 episodes');
    expect(progressLabel(seasonContent(3, null))).toBe('3 episodes (total not known)');
    expect(progressLabel(movieContent(0))).toBe('Not linked yet');
  });

  it('puts the worst gaps first and complete or skipped ones last', () => {
    const skipped = row('Bonus disc', { state: 'skipped', linkedFileCount: 0 });
    const order = sortByGap([alien, skipped, heat, friends]).map((r) => r.id);
    expect(order).toEqual(['Friends: Season 1', 'Heat', 'Alien', 'Bonus disc']);
    expect([friends, heat, alien, skipped].map(isIncomplete)).toEqual([true, true, false, false]);
  });
});

describe('Box sets & files list', () => {
  beforeEach(() => Object.values(api).forEach((fn) => fn.mockReset()));

  it('lists every box set and disc, worst gaps first, with what is missing', async () => {
    api.get.mockResolvedValue(coverage([alien, heat, friends]));
    show(<ReleaseCoverageList />);
    const table = await screen.findByRole('table', { name: 'Box sets and discs' });
    expect(api.get).toHaveBeenCalledWith(COVERAGE);
    const titles = within(table).getAllByRole('link').map((a) => a.textContent);
    expect(titles).toEqual(['Friends: Season 1', 'Heat', 'Alien']);
    expect(within(table).getByRole('link', { name: 'Friends: Season 1' })).toHaveAttribute('href', '/discs/sets/Friends%3A%20Season%201');

    const friendsRow = within(table).getByRole('link', { name: 'Friends: Season 1' }).closest('tr') as HTMLElement;
    expect(within(friendsRow).getByText('Should give you 22 episodes, you have 18.')).toBeInTheDocument();
    expect(within(friendsRow).getByText('4')).toBeInTheDocument();
    expect(within(friendsRow).getByText('Some missing')).toBeInTheDocument();
    expect(within(friendsRow).getByRole('button', { name: 'Link files to Friends: Season 1' })).toHaveTextContent('3 files to link');

    const alienRow = within(table).getByRole('link', { name: 'Alien' }).closest('tr') as HTMLElement;
    expect(within(alienRow).getByText('Complete')).toBeInTheDocument();
    expect(within(alienRow).queryByRole('button')).not.toBeInTheDocument();
    expect(screen.getByText('2 of 3 still need files.')).toBeInTheDocument();
    expect(screen.getByText(/1 box set or disc has files in the library that probably came from it/)).toBeInTheDocument();
  });

  it('hides complete ones with "Incomplete only", and says when nothing is missing', async () => {
    api.get.mockResolvedValue(coverage([alien, heat, friends]));
    const { unmount } = show(<ReleaseCoverageList />);
    const table = await screen.findByRole('table', { name: 'Box sets and discs' });
    fireEvent.click(screen.getByRole('switch', { name: 'Incomplete only' }));
    expect(within(table).getAllByRole('link').map((a) => a.textContent)).toEqual(['Friends: Season 1', 'Heat']);
    fireEvent.click(screen.getByRole('switch', { name: 'Has files to link' }));
    expect(within(table).getAllByRole('link').map((a) => a.textContent)).toEqual(['Friends: Season 1']);
    unmount();

    api.get.mockResolvedValue(coverage([alien]));
    show(<ReleaseCoverageList />);
    expect(await screen.findByText('None of them is missing files.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('switch', { name: 'Incomplete only' }));
    expect(screen.getByText('Nothing is missing')).toBeInTheDocument();
    expect(screen.getByText('Every box set and disc has all its files.')).toBeInTheDocument();
  });

  it('offers a first step when nothing is catalogued', async () => {
    api.get.mockResolvedValue(coverage([]));
    const onAddDisc = vi.fn();
    show(<ReleaseCoverageList onAddDisc={onAddDisc} />);
    expect(await screen.findByText('Nothing to compare yet')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Add a disc' }));
    expect(onAddDisc).toHaveBeenCalled();
  });

  it('says so when the backend fails, and retries', async () => {
    api.get.mockRejectedValueOnce(new ApiError(500, 'boom'));
    api.get.mockResolvedValueOnce(coverage([alien]));
    show(<ReleaseCoverageList />);
    expect(await screen.findByText(/The list could not be loaded/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('link', { name: 'Alien' })).toBeInTheDocument();
  });

  it('links files from the list and refreshes it', async () => {
    let linked = false;
    api.get.mockImplementation(async (path: string) => {
      if (path === COVERAGE) {
        return coverage(linked
          ? [{ ...friends, state: 'complete', missing: 0, candidates: 0, preselected: 0, contents: [seasonContent(21, 22)] }, alien]
          : [friends, alien]);
      }
      if (path === '/api/catalog/releases/Friends%3A%20Season%201/file-suggestions') {
        return linked ? suggestions([], 21) : suggestions([file('e19'), file('e20'), file('e21')]);
      }
      throw new Error(`unexpected GET ${path}`);
    });
    api.post.mockImplementation(async () => {
      linked = true;
      return { releaseId: 'Friends: Season 1', discId: null, linked: ['e19', 'e20', 'e21'] };
    });

    show(<ReleaseCoverageList />);
    fireEvent.click(await screen.findByRole('button', { name: 'Link files to Friends: Season 1' }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(await within(dialog).findByRole('button', { name: 'Link 3 files' }));

    // Three files: no confirm step.
    await waitFor(() => expect(api.post).toHaveBeenCalledWith(
      '/api/catalog/releases/Friends%3A%20Season%201/link-files', { fileIds: ['e19', 'e20', 'e21'] },
    ));
    expect(await within(dialog).findByText('Linked 3 files to Friends: Season 1.')).toBeInTheDocument();
    await waitFor(() => expect(api.get.mock.calls.filter(([p]) => p === COVERAGE)).toHaveLength(2));
    expect(await within(dialog).findByText('21 of 22 episodes')).toBeInTheDocument();
    fireEvent.click(within(dialog).getByText('Close', { selector: 'button' }));
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Link files to Friends: Season 1' })).not.toBeInTheDocument());
  });
});

describe('Suggested files', () => {
  beforeEach(() => Object.values(api).forEach((fn) => fn.mockReset()));

  it('ticks the likely files, says why each is suggested, and links only the ticked ones', async () => {
    api.get.mockResolvedValue(suggestions([
      file('e19'),
      file('e20', { fit: 'mismatch', preselected: false, width: 1920, height: 1080 }),
    ]));
    api.post.mockResolvedValue({ releaseId: 'box', discId: null, linked: ['e19'] });
    const onLinked = vi.fn();
    show(<SuggestedFilesPanel releaseId="box" releaseTitle="Friends: Season 1" onLinked={onLinked} />);

    expect(await screen.findByText('Friends, season 1:')).toBeInTheDocument();
    expect(screen.getByText('18 of 22 episodes')).toBeInTheDocument();
    const e19 = screen.getByRole('checkbox', { name: 'Select e19.mkv' });
    const e20 = screen.getByRole('checkbox', { name: 'Select e20.mkv' });
    expect(e19).toBeChecked();
    expect(e20).not.toBeChecked();
    expect(screen.getByText('S01E19')).toBeInTheDocument();
    expect(screen.getByText('It is an episode of Friends, season 1 and is not linked to any disc; 720x480 matches DVD.')).toBeInTheDocument();
    expect(screen.getByText('It is an episode of Friends, season 1 and is not linked to any disc; but 1920x1080 does not match DVD.')).toBeInTheDocument();
    expect(screen.getByText('Size differs')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('checkbox', { name: 'Select all files' }));
    expect(e20).toBeChecked();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select all files' }));
    expect(e19).not.toBeChecked();
    expect(screen.getByRole('button', { name: 'Link files' })).toBeDisabled();
    fireEvent.click(e19);

    fireEvent.click(screen.getByRole('button', { name: 'Link 1 file' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/catalog/releases/box/link-files', { fileIds: ['e19'] }));
    await waitFor(() => expect(onLinked).toHaveBeenCalledWith(['e19']));
    expect(api.get).toHaveBeenCalledTimes(2);  // suggestions read again after linking
  });

  it('asks before linking more than five files', async () => {
    const many = Array.from({ length: 7 }, (_, i) => file(`e${i + 10}`));
    api.get.mockResolvedValue(suggestions(many));
    api.post.mockResolvedValue({ releaseId: 'box', discId: null, linked: many.map((f) => f.id) });
    show(<SuggestedFilesPanel releaseId="box" releaseTitle="Friends: Season 1" />);

    fireEvent.click(await screen.findByRole('button', { name: 'Link 7 files' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('They will be recorded as coming from Friends: Season 1.')).toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();

    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(api.post).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Link 7 files' }));
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Link 7 files' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/catalog/releases/box/link-files', { fileIds: many.map((f) => f.id) }));
    expect((await screen.findAllByText('Linked 7 files to Friends: Season 1.')).length).toBeGreaterThan(0);
  });

  it('says nothing is missing when every title has its files', async () => {
    api.get.mockResolvedValue(suggestions([], 22, 22));
    show(<SuggestedFilesPanel releaseId="box" releaseTitle="Friends: Season 1" />);
    expect(await screen.findByText('Nothing is missing')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Link/ })).not.toBeInTheDocument();
  });

  it('refreshes and says so when a file has gone', async () => {
    api.get.mockResolvedValue(suggestions([file('e19')]));
    api.post.mockRejectedValue(new ApiError(404, '{"detail":{"code":"files_not_found"}}'));
    show(<SuggestedFilesPanel releaseId="box" releaseTitle="Friends: Season 1" />);
    fireEvent.click(await screen.findByRole('button', { name: 'Link 1 file' }));
    expect(await screen.findByText('Some of these files no longer exist. Nothing was linked; the list has been refreshed.')).toBeInTheDocument();
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2));
  });

  it('shows an error with a retry when suggestions cannot be loaded', async () => {
    api.get.mockRejectedValueOnce(new ApiError(500, 'down'));
    api.get.mockResolvedValueOnce(suggestions([file('e19')]));
    show(<SuggestedFilesPanel releaseId="box" releaseTitle="Friends: Season 1" />);
    expect(await screen.findByText(/The suggested files could not be loaded/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('checkbox', { name: 'Select e19.mkv' })).toBeChecked();
  });
});

describe('Box set page', () => {
  beforeEach(() => {
    Object.values(api).forEach((fn) => fn.mockReset());
    route.params = { id: 'box' };
  });

  const release = {
    id: 'box', title: 'Friends: Season 1', packaging: 'box_set', expectedDiscCount: 4,
    discs: [
      { id: 'd2', title: 'Friends - Disc 2', discNumber: 2, format: 'DVD', linkedFileCount: 0 },
      { id: 'd1', title: 'Friends - Disc 1', discNumber: 1, format: 'DVD', linkedFileCount: 6 },
    ],
  };

  it('shows its discs and links files to the disc picked', async () => {
    api.get.mockImplementation(async (path: string) => {
      if (path === '/api/catalog/releases/box') return release;
      if (path === '/api/catalog/releases/box/file-suggestions') return suggestions([file('e19')]);
      throw new Error(`unexpected GET ${path}`);
    });
    api.post.mockResolvedValue({ releaseId: 'box', discId: 'd2', linked: ['e19'] });
    show(<ReleasePage />);

    expect(await screen.findByRole('heading', { level: 1, name: 'Friends: Season 1' })).toBeInTheDocument();
    expect(screen.getByText('Box set · 2 discs of 4')).toBeInTheDocument();
    expect(screen.getByText('Disc 1 (DVD): 6 files').closest('a')).toHaveAttribute('href', '/discs/discs/d1');
    expect(screen.getByText('Disc 2 (DVD): not ripped')).toBeInTheDocument();

    fireEvent.mouseDown(await screen.findByRole('combobox', { name: /Which disc/ }));
    fireEvent.click(await screen.findByRole('option', { name: 'Disc 2 (DVD)' }));
    fireEvent.click(screen.getByRole('button', { name: 'Link 1 file' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/catalog/releases/box/link-files', { fileIds: ['e19'], discId: 'd2' }));
    // The page reads the release again for the new disc counts.
    await waitFor(() => expect(api.get.mock.calls.filter(([p]) => p === '/api/catalog/releases/box')).toHaveLength(2));
  });

  it('says so when the box set does not exist', async () => {
    route.params = { id: 'gone' };
    api.get.mockRejectedValue(new ApiError(404, 'Release not found'));
    show(<ReleasePage />);
    expect(await screen.findByText('This box set or disc could not be found.')).toBeInTheDocument();
  });

  it('says so when the backend fails', async () => {
    api.get.mockRejectedValue(new ApiError(500, 'down'));
    show(<ReleasePage />);
    expect(await screen.findByText(/This box set could not be loaded/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  });
});
