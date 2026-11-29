import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { vi, describe, it, expect, beforeEach } from 'vitest';

const mocks = vi.hoisted(() => ({
  getMissingFiles: vi.fn(),
  checkMissingFiles: vi.fn(),
  clearMissingFiles: vi.fn(),
}));

vi.mock('@/service/ingress/IngressAutomationService', () => ({ default: mocks }));

import IngressMissingFilesBanner, {
  missingFilesHeadline,
} from '../../../src/app/admin/_components/ingress/IngressMissingFilesBanner';
import IngressStatusStrip, { watcherLabel } from '../../../src/app/admin/_components/ingress/IngressStatusStrip';
import { bulkConfirmCopy, getRetryEligibleItems } from '../../../src/service/ingress/ingressQueueModel';

const twoGone = {
  total: 2,
  items: [
    { id: 'a', file_path: '/ingest/A (2001)/a.mkv', file_name: 'a.mkv', status: 'needs_review', missing_since: null },
    { id: 'b', file_path: '/ingest/B (2002)/b.mkv', file_name: 'b.mkv', status: 'needs_review', missing_since: null },
  ],
};

describe('IngressMissingFilesBanner', () => {
  beforeEach(() => {
    Object.values(mocks).forEach((mock) => {
      mock.mockReset();
    });
    mocks.checkMissingFiles.mockResolvedValue({ marked: 0, restored: 0 });
  });

  it('shows nothing when every file is still there', async () => {
    mocks.getMissingFiles.mockResolvedValue({ total: 0, items: [] });
    const { container } = render(<IngressMissingFilesBanner />);
    await waitFor(() => expect(mocks.getMissingFiles).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });

  it('says how many files are gone and lists them on request', async () => {
    mocks.getMissingFiles.mockResolvedValue({ ...twoGone, total: 5 });
    render(<IngressMissingFilesBanner />);

    expect(await screen.findByText('5 files are no longer in the ingest folder')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Show' }));
    expect(await screen.findByText('/ingest/A (2001)/a.mkv')).toBeInTheDocument();
    expect(screen.getByText('and 3 more')).toBeInTheDocument();
  });

  it('clears only after the question is answered, then tells the page to reload', async () => {
    mocks.getMissingFiles.mockResolvedValueOnce(twoGone).mockResolvedValue({ total: 0, items: [] });
    mocks.clearMissingFiles.mockResolvedValue({ cleared: 2 });
    const onChanged = vi.fn();
    render(<IngressMissingFilesBanner onChanged={onChanged} />);

    fireEvent.click(await screen.findByRole('button', { name: 'Clear all' }));
    expect(screen.getByText('Clear the files that are gone?')).toBeInTheDocument();
    expect(mocks.clearMissingFiles).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Clear 2' }));
    await waitFor(() => expect(onChanged).toHaveBeenCalledTimes(1));
    expect(mocks.clearMissingFiles).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(screen.queryByText(/no longer in the ingest folder/)).not.toBeInTheDocument());
  });

  it('checks the folder again on request', async () => {
    mocks.getMissingFiles.mockResolvedValue(twoGone);
    mocks.checkMissingFiles.mockResolvedValue({ marked: 0 });
    render(<IngressMissingFilesBanner />);

    await waitFor(() => expect(mocks.checkMissingFiles).toHaveBeenCalledWith(true));
    fireEvent.click(await screen.findByRole('button', { name: 'Check again' }));
    await waitFor(() => expect(mocks.checkMissingFiles).toHaveBeenCalledTimes(2));
    expect(mocks.checkMissingFiles).toHaveBeenLastCalledWith();
  });

  it('looks at the disk when it opens and reloads when something changed', async () => {
    mocks.getMissingFiles.mockResolvedValueOnce({ total: 0, items: [] }).mockResolvedValue(twoGone);
    mocks.checkMissingFiles.mockResolvedValue({ marked: 2, restored: 0 });
    const onChanged = vi.fn();
    render(<IngressMissingFilesBanner onChanged={onChanged} />);

    expect(await screen.findByText('2 files are no longer in the ingest folder')).toBeInTheDocument();
    expect(onChanged).toHaveBeenCalledTimes(1);
  });
});

describe('Inbox wording helpers', () => {
  it('counts one file in the singular', () => {
    expect(missingFilesHeadline(1)).toBe('1 file is no longer in the ingest folder');
  });

  it('describes the watcher in one phrase', () => {
    expect(watcherLabel(null)).toBe('Watcher stopped');
    expect(watcherLabel({ is_running: true, watched_paths: ['/a'] } as never)).toBe('Watching 1 folder');
    expect(watcherLabel({ is_running: true, watched_paths: ['/a', '/b'] } as never)).toBe('Watching 2 folders');
  });

  it('says what a bulk accept and a bulk dismiss will do', () => {
    expect(bulkConfirmCopy('accept', 3)).toMatchObject({ title: 'Accept 3 files?', confirmLabel: 'Move 3 files' });
    expect(bulkConfirmCopy('dismiss', 1)).toMatchObject({ title: 'Dismiss 1 file?', confirmLabel: 'Dismiss 1 file' });
  });

  it('lets a dismissed file be retried', () => {
    const items = [{ id: '1', status: 'dismissed' }, { id: '2', status: 'completed' }] as never[];
    expect(getRetryEligibleItems(items)).toHaveLength(1);
  });
});

describe('IngressStatusStrip', () => {
  it('shows the watcher and only the statuses that have files waiting', () => {
    render(
      <IngressStatusStrip
        watcher={{ is_running: true, watched_paths: ['/ingest'] } as never}
        queueStatus={{ total: 9, counts: { needs_review: 4, pending: 0, completed: 5, dismissed: 2 }, recent: [] }}
        health={{ ingress_paths: [{ path: '/ingest', exists: true }] }}
        working={false}
        onRefresh={vi.fn()}
      />,
    );

    expect(screen.getByText('Watching 1 folder')).toBeInTheDocument();
    expect(screen.getByText('Needs review: 4')).toBeInTheDocument();
    expect(screen.queryByText(/Organized/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Dismissed/)).not.toBeInTheDocument();
    expect(screen.queryByText(/not reachable/)).not.toBeInTheDocument();
  });
});
