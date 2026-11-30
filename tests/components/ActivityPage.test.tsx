/**
 * The Activity page (/activity) with the api wrapper stubbed: the list, the filter, what each
 * row offers, and undo with its confirmation.
 */
import React from 'react';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { vi, describe, it, expect, beforeEach } from 'vitest';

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

const notify = vi.fn();
vi.mock('@/context/NotificationContext', () => ({ useNotify: () => notify }));

import ActivityRoute from '../../src/app/activity/page';
import { ApiError } from '../../src/service/api/apiClient';
import {
  folderOf,
  restoreConfirmCopy,
  restoreErrorText,
  undoConfirmCopy,
  undoErrorText,
  undoLabel,
  type ActivityEntry,
  type DeletedEntry,
} from '../../src/service/activity/ActivityService';

const entry = (overrides: Partial<ActivityEntry>): ActivityEntry => ({
  id: 'item:q1',
  kind: 'filed',
  at: '2026-11-26T16:46:49+00:00',
  name: 'Heat (1995).mkv',
  from: '/ingest/HEAT/title_t00.mkv',
  to: '/library/Movies/Heat (1995)/Heat (1995).mkv',
  fileCount: 1,
  files: [],
  state: 'done',
  undoneAt: null,
  error: null,
  canUndo: true,
  blockedReason: null,
  ...overrides,
});

const ENTRIES = [
  entry({}),
  entry({ id: 'batch:b1', kind: 'renamed', name: 'Alien (1979).mkv', fileCount: 2 }),
  entry({ id: 'queue:q9', kind: 'ignored', name: 'sample.mkv', from: '/ingest/Junk/sample.mkv', to: null }),
  entry({ id: 'op:o1', kind: 'renamed', name: 'Old.mkv', state: 'undone', canUndo: false, undoneAt: '2026-11-27T10:00:00+00:00' }),
  entry({ id: 'item:q2', name: 'Moved twice.mkv', canUndo: false, blockedReason: 'This file was moved again afterwards. Undo that change first.' }),
];

const page = (items = ENTRIES, total = items.length) => ({
  items,
  total,
  counts: { all: 5, filed: 2, renamed: 2, ignored: 1 },
});

const rowOf = (name: string) => screen.getByText(name).closest('tr') as HTMLElement;

describe('activity wording', () => {
  it('asks in terms of what happens to the files', () => {
    expect(undoConfirmCopy(entry({})).description).toMatch(/back to the ingest folder/);
    expect(undoConfirmCopy(entry({ kind: 'renamed', fileCount: 2 })).confirmLabel).toBe('Move 2 files back');
    expect(undoConfirmCopy(entry({ kind: 'ignored' })).description).toMatch(/has not moved/);
    expect(undoLabel(entry({ kind: 'dismissed' }))).toBe('Put back');
    expect(undoLabel(entry({ kind: 'fixed' }))).toBe('Undo');
  });

  it('shows the reasons an undo was refused', () => {
    const body = JSON.stringify({ detail: { message: 'Nothing was undone', problems: ['The file is no longer at /x'] } });
    expect(undoErrorText(new ApiError(409, body))).toBe('Nothing was undone. The file is no longer at /x');
    expect(undoErrorText(new Error('offline'))).toBe('offline');
  });

  it('cuts a path down to its folder', () => {
    expect(folderOf('/ingest/Junk/sample.mkv')).toBe('/ingest/Junk');
    expect(folderOf('C:\\ingest\\a.mkv')).toBe('C:\\ingest');
    expect(folderOf(null)).toBe('');
  });
});

describe('Activity page', () => {
  beforeEach(() => {
    get.mockReset();
    post.mockReset();
    notify.mockReset();
    get.mockResolvedValue(page());
  });

  it('lists what happened with the right action on each row', async () => {
    render(<ActivityRoute />);
    await screen.findByText('Heat (1995).mkv');

    expect(get).toHaveBeenCalledWith('/api/activity?kind=all&limit=50&offset=0');
    expect(within(rowOf('Heat (1995).mkv')).getByRole('button', { name: 'Undo Heat (1995).mkv' })).toBeEnabled();
    expect(within(rowOf('Alien (1979).mkv')).getByText('and 1 more')).toBeInTheDocument();
    expect(within(rowOf('sample.mkv')).getByRole('button', { name: 'Put back sample.mkv' })).toBeInTheDocument();
    expect(within(rowOf('Old.mkv')).getByText(/^Undone /)).toBeInTheDocument();
    expect(within(rowOf('Old.mkv')).queryByRole('button')).toBeNull();
    expect(within(rowOf('Moved twice.mkv')).getByText(/moved again afterwards/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Filed (2)' })).toBeInTheDocument();
  });

  it('asks before undoing, then undoes and reloads', async () => {
    post.mockResolvedValue({ success: true, data: { message: 'Moved 1 file back.' } });
    render(<ActivityRoute />);
    fireEvent.click(await screen.findByRole('button', { name: 'Undo Heat (1995).mkv' }));

    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByText('Undo filing Heat (1995).mkv?')).toBeInTheDocument();
    expect(post).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Move 1 file back' }));

    await waitFor(() => expect(notify).toHaveBeenCalledWith('Moved 1 file back.', 'success'));
    expect(post).toHaveBeenCalledWith('/api/activity/undo', { id: 'item:q1' });
    // Each load reads the list and the Deleted count: two on open, two more on the reload.
    await waitFor(() => expect(get).toHaveBeenCalledTimes(4));
  });

  it('says why when the undo is refused', async () => {
    const body = JSON.stringify({ detail: { message: 'Nothing was undone', problems: ['Organized file is gone: /x'] } });
    post.mockRejectedValue(new ApiError(409, body));
    render(<ActivityRoute />);
    fireEvent.click(await screen.findByRole('button', { name: 'Put back sample.mkv' }));
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Put back' }));

    await waitFor(() => expect(notify).toHaveBeenCalledWith('Nothing was undone. Organized file is gone: /x', 'error'));
  });

  it('filters by kind and loads more', async () => {
    get.mockResolvedValue(page(ENTRIES, 120));
    render(<ActivityRoute />);
    fireEvent.click(await screen.findByRole('button', { name: /Show more \(115 left\)/ }));
    await waitFor(() => expect(get).toHaveBeenCalledWith('/api/activity?kind=all&limit=55&offset=0'));

    fireEvent.click(screen.getByRole('button', { name: 'Ignored (1)' }));
    await waitFor(() => expect(get).toHaveBeenCalledWith('/api/activity?kind=ignored&limit=50&offset=0'));
  });

  it('says so when nothing has happened yet', async () => {
    get.mockResolvedValue({ items: [], total: 0, counts: { all: 0, filed: 0, renamed: 0, ignored: 0 } });
    render(<ActivityRoute />);
    expect(await screen.findByText('Nothing here yet')).toBeInTheDocument();
  });
});

const deletedEntry = (overrides: Partial<DeletedEntry>): DeletedEntry => ({
  id: 'del-1',
  kind: 'disc',
  kindLabel: 'Disc',
  recordId: 'disc-1',
  name: 'Heat',
  deletedAt: '2026-11-29T10:00:00+00:00',
  restoredAt: null,
  note: null,
  linked: '2 files, 1 loan',
  state: 'deleted',
  canRestore: true,
  ...overrides,
});

const DELETED = [
  deletedEntry({}),
  deletedEntry({ id: 'del-2', kind: 'wishlist', kindLabel: 'Wishlist entry', name: 'Ran', linked: null }),
  deletedEntry({ id: 'del-3', name: 'Alien', state: 'restored', canRestore: false, restoredAt: '2026-11-30T09:00:00+00:00' }),
];

describe('Activity page: Deleted', () => {
  beforeEach(() => {
    get.mockReset();
    post.mockReset();
    notify.mockReset();
    get.mockImplementation((path: string) => Promise.resolve(
      path.startsWith('/api/activity/deleted') ? { items: DELETED, total: DELETED.length } : page(),
    ));
  });

  it('shows the count, then what was deleted with a Restore button', async () => {
    render(<ActivityRoute />);
    fireEvent.click(await screen.findByRole('button', { name: 'Deleted (3)' }));
    await screen.findByText('Heat');

    expect(get).toHaveBeenCalledWith('/api/activity/deleted?limit=50&offset=0');
    expect(within(rowOf('Heat')).getByText('Had linked: 2 files, 1 loan')).toBeInTheDocument();
    expect(within(rowOf('Heat')).getByRole('button', { name: 'Restore Heat' })).toBeEnabled();
    expect(within(rowOf('Ran')).getByText('Wishlist entry')).toBeInTheDocument();
    expect(within(rowOf('Alien')).getByText(/^Restored /)).toBeInTheDocument();
    expect(within(rowOf('Alien')).queryByRole('button')).toBeNull();
  });

  it('asks before restoring, then says what could not come back', async () => {
    post.mockResolvedValue({ success: true, data: {
      message: 'Restored Heat. 1 file linked to this disc is linked to something else now, so it was left there.',
      problems: ['1 file linked to this disc is linked to something else now, so it was left there.'],
    } });
    render(<ActivityRoute />);
    fireEvent.click(await screen.findByRole('button', { name: 'Deleted (3)' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Restore Heat' }));

    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByText('Restore Heat?')).toBeInTheDocument();
    expect(within(dialog).getByText(/It had 2 files, 1 loan linked to it/)).toBeInTheDocument();
    expect(post).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Restore' }));

    await waitFor(() => expect(notify).toHaveBeenCalledWith(expect.stringMatching(/linked to something else now/), 'info'));
    expect(post).toHaveBeenCalledWith('/api/activity/deleted/del-1/restore', {});
  });

  it('says why a restore was refused', async () => {
    const body = JSON.stringify({ detail: { code: 'ID_TAKEN', message: 'Something with the same id is in the catalog again, so Heat was not restored. Nothing was changed.' } });
    post.mockRejectedValue(new ApiError(409, body));
    render(<ActivityRoute />);
    fireEvent.click(await screen.findByRole('button', { name: 'Deleted (3)' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Restore Heat' }));
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Restore' }));
    await waitFor(() => expect(notify).toHaveBeenCalledWith(expect.stringMatching(/^Something with the same id/), 'error'));
    expect(restoreErrorText(new Error('offline'))).toBe('offline');
  });

  it('says so when nothing was deleted', async () => {
    get.mockImplementation((path: string) => Promise.resolve(
      path.startsWith('/api/activity/deleted') ? { items: [], total: 0 } : page(),
    ));
    render(<ActivityRoute />);
    fireEvent.click(await screen.findByRole('button', { name: 'Deleted (0)' }));
    expect(await screen.findByText('Nothing deleted')).toBeInTheDocument();
  });

  it('words the restore question by kind', () => {
    const copy = restoreConfirmCopy(deletedEntry({ kindLabel: 'Wishlist entry', name: 'Ran', linked: null }));
    expect(copy.description).toMatch(/^The wishlist entry comes back/);
    expect(copy.description).not.toMatch(/linked to it/);
  });
});
