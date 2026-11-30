import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('next/link', () => ({
  default: React.forwardRef<HTMLAnchorElement, any>(({ href, children, ...rest }, ref) => (
    <a ref={ref} href={typeof href === 'string' ? href : href.pathname} {...rest}>{children}</a>
  )),
}));

const system = vi.hoisted(() => ({ getSetupState: vi.fn(), setChecklistDismissed: vi.fn() }));
vi.mock('@/service/system/SystemStatusService', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/system/SystemStatusService')>();
  return { ...actual, getSetupState: system.getSetupState, setChecklistDismissed: system.setChecklistDismissed };
});

import SetupChecklist from '@/app/dashboard/_components/home/SetupChecklist';
import { publishRipperJobs, resetRipperJobsStore } from '@/store/useRipperJobsStore';
import { NotificationProvider } from '@/context/NotificationContext';

const setupAll = { ingestFolder: true, libraryFolder: true, metadataKey: true, ripperConfigured: true, checklistDismissed: false };

function renderCard(props: Partial<React.ComponentProps<typeof SetupChecklist>> = {}) {
  return render(
    <NotificationProvider>
      <SetupChecklist watcherRunning watcherLoading={false} discCount={2} statsLoading={false} {...props} />
    </NotificationProvider>,
  );
}

const step = (id: string) => document.querySelector(`[data-step="${id}"]`) as HTMLElement;

describe('Home setup checklist', () => {
  beforeEach(() => {
    resetRipperJobsStore();
    system.getSetupState.mockReset().mockResolvedValue(setupAll);
    system.setChecklistDismissed.mockReset().mockResolvedValue(undefined);
  });

  it('shows nothing while the server or the page data are still loading', async () => {
    let resolve: (value: typeof setupAll) => void = () => {};
    system.getSetupState.mockReturnValue(new Promise((r) => { resolve = r; }));
    const { rerender } = renderCard({ watcherLoading: true });
    expect(screen.queryByText('Get set up')).not.toBeInTheDocument();
    expect(document.querySelector('[data-state="todo"]')).toBeNull();

    await act(async () => resolve({ ...setupAll, ingestFolder: false }));
    expect(screen.queryByText('Get set up')).not.toBeInTheDocument();

    rerender(
      <NotificationProvider>
        <SetupChecklist watcherRunning watcherLoading={false} discCount={2} statsLoading={false} />
      </NotificationProvider>,
    );
    expect(await screen.findByText('Get set up')).toBeInTheDocument();
  });

  it('lists what is left, ticking what is done, with a link to where each step is done', async () => {
    system.getSetupState.mockResolvedValue({ ...setupAll, libraryFolder: false, metadataKey: false });
    act(() => publishRipperJobs([]));
    renderCard({ watcherRunning: false, discCount: 0 });

    expect(await screen.findByText('Get set up')).toBeInTheDocument();
    expect(screen.getByText('2 of 6 done')).toBeInTheDocument();
    expect(step('ingest')).toHaveAttribute('data-state', 'done');
    expect(step('ripper')).toHaveAttribute('data-state', 'done');
    expect(step('library')).toHaveAttribute('data-state', 'todo');
    expect(within(step('library')).getByRole('link')).toHaveAttribute('href', '/settings?tab=ingest');
    expect(within(step('disc')).getByRole('link', { name: 'Open Discs & Tapes' })).toHaveAttribute('href', '/discs');
    expect(within(step('watcher')).getByText(/Not done yet/)).toBeInTheDocument();
  });

  it('shows the ripper as checking until its first answer, and leaves it out when there is none', async () => {
    const { unmount } = renderCard();
    expect(await screen.findByText('Get set up')).toBeInTheDocument();
    expect(step('ripper')).toHaveAttribute('data-state', 'unknown');
    act(() => publishRipperJobs(null));
    expect(step('ripper')).toHaveAttribute('data-state', 'todo');
    unmount();

    system.getSetupState.mockResolvedValue({ ...setupAll, ripperConfigured: false, ingestFolder: false });
    renderCard();
    expect(await screen.findByText('Get set up')).toBeInTheDocument();
    expect(step('ripper')).toBeNull();
  });

  it('shrinks to one line when everything is done, and is dismissed for good', async () => {
    act(() => publishRipperJobs([]));
    renderCard();
    expect(await screen.findByText('Setup is complete: every step is done.')).toBeInTheDocument();
    expect(screen.queryByRole('list', { name: 'Setup steps' })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Show steps' }));
    expect(await screen.findByRole('list', { name: 'Setup steps' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
    await waitFor(() => expect(system.setChecklistDismissed).toHaveBeenCalledWith(true));
    await waitFor(() => expect(screen.queryByText(/Setup is complete/)).not.toBeInTheDocument());
  });

  it('stays away once dismissed, and on a server without the checklist route', async () => {
    system.getSetupState.mockResolvedValue({ ...setupAll, ingestFolder: false, checklistDismissed: true });
    const { unmount } = renderCard();
    await waitFor(() => expect(system.getSetupState).toHaveBeenCalled());
    await act(async () => {});
    expect(screen.queryByText('Get set up')).not.toBeInTheDocument();
    unmount();

    system.getSetupState.mockRejectedValue(new Error('Not Found'));
    renderCard();
    await waitFor(() => expect(system.getSetupState).toHaveBeenCalledTimes(2));
    await act(async () => {});
    expect(screen.queryByText('Get set up')).not.toBeInTheDocument();
  });
});
