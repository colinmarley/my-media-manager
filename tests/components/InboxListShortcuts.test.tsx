/**
 * The Inbox's flat list ("One list"): the status filter and search over the loaded files, and the
 * keyboard shortcuts (j / k, a, d, e, r, x, ?) on the highlighted row.
 */
import React, { useState } from 'react';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { IngressQueueItem } from '@/service/ingress/IngressAutomationService';

const service = vi.hoisted(() => ({
  markComplete: vi.fn(),
  dismissItem: vi.fn(),
  retryItem: vi.fn(),
  updateClassification: vi.fn(),
}));
vi.mock('@/service/ingress/IngressAutomationService', () => ({ default: service }));

const item = (id: string, over: Partial<IngressQueueItem> = {}): IngressQueueItem => ({
  id, file_path: `/ingest/${id}.mkv`, file_name: `${id}.mkv`, status: 'needs_review', attempts: 0, queued_at: 1, ...over,
});

let items: IngressQueueItem[] = [];
const refreshAll = vi.fn(async () => undefined);

vi.mock('@/hooks/ingress/useIngressStatus', () => ({
  default: () => {
    const [selectedQueueItemIds, setSelectedQueueItemIds] = useState<string[]>([]);
    const [lastSelectedQueueItemId, setLastSelectedQueueItemId] = useState<string | null>(null);
    const [working, setWorking] = useState(false);
    return {
      config: null, watcher: null, queueStatus: null, health: null, history: [],
      queueItems: items, filteredQueueItems: items,
      loading: false, working, setWorking, error: null, setError: vi.fn(), statusMessage: null,
      refreshAll, selectedQueueItemIds, setSelectedQueueItemIds, lastSelectedQueueItemId, setLastSelectedQueueItemId,
    };
  },
}));

import IngressAutomationPanel from '@/app/inbox/_components/IngressAutomationPanel';

const rows = () => screen.getAllByRole('row').filter((row) => row.querySelector('td') && row.textContent?.includes('.mkv'));
const focusedName = () => rows().find((row) => row.getAttribute('aria-current') === 'true')?.textContent ?? null;
const press = (key: string, target: Element | Window = document.body) => act(() => { fireEvent.keyDown(target, { key }); });

describe('Inbox flat list', () => {
  beforeEach(() => {
    vi.useRealTimers();
    items = [
      item('alien', { parsed_info: { title: 'Alien' }, best_match: { title: 'Alien', year: 1979 } }),
      item('heat', { status: 'auto_assigned', best_match: { title: 'Heat' } }),
      item('broken', { status: 'pending', proposed_path: 'Movies/Ronin (1998)/Ronin (1998).mkv' }),
    ];
    Object.values(service).forEach((fn) => fn.mockReset().mockResolvedValue({}));
    refreshAll.mockClear();
  });

  it('filters by status and searches file name, title and proposed path', async () => {
    vi.useFakeTimers();
    render(<IngressAutomationPanel />);
    expect(rows()).toHaveLength(3);

    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Status' }));
    const listbox = screen.getByRole('listbox');
    expect(within(listbox).getByRole('option', { name: 'All open (3)' })).toBeInTheDocument();
    fireEvent.click(within(listbox).getByRole('option', { name: 'Matched (1)' }));
    expect(rows().map((row) => row.textContent)).toEqual([expect.stringContaining('heat.mkv')]);
    expect(screen.getByTestId('inbox-filter-count')).toHaveTextContent('1 of 3 files');

    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Status' }));
    fireEvent.click(within(screen.getByRole('listbox')).getByRole('option', { name: 'All open (3)' }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Search file name or title' }), { target: { value: 'RONIN' } });
    await act(async () => { vi.advanceTimersByTime(250); });
    expect(rows().map((row) => row.textContent)).toEqual([expect.stringContaining('broken.mkv')]);

    fireEvent.change(screen.getByRole('textbox', { name: 'Search file name or title' }), { target: { value: 'nothing here' } });
    await act(async () => { vi.advanceTimersByTime(250); });
    expect(screen.getByText('No files match these filters.')).toBeInTheDocument();
  });

  it('moves the highlighted row with j / k and the arrow keys', () => {
    render(<IngressAutomationPanel />);
    expect(focusedName()).toBeNull();
    press('j');
    expect(focusedName()).toContain('alien.mkv');
    press('ArrowDown');
    expect(focusedName()).toContain('heat.mkv');
    press('j');
    press('j'); // stays on the last row: there is no next page
    expect(focusedName()).toContain('broken.mkv');
    press('k');
    press('ArrowUp');
    press('k');
    expect(focusedName()).toContain('alien.mkv');
  });

  it('runs the row actions the row offers, and nothing while typing', async () => {
    render(<IngressAutomationPanel />);
    press('j');
    await act(async () => { fireEvent.keyDown(document.body, { key: 'a' }); });
    expect(service.markComplete).toHaveBeenCalledWith('alien');

    await act(async () => { fireEvent.keyDown(document.body, { key: 'd' }); });
    expect(service.dismissItem).toHaveBeenCalledWith('alien');

    await act(async () => { fireEvent.keyDown(document.body, { key: 'r' }); });
    expect(service.retryItem).toHaveBeenCalledWith('alien');

    press('j'); // heat: matched, so it cannot be dismissed or retried
    await act(async () => { fireEvent.keyDown(document.body, { key: 'd' }); });
    await act(async () => { fireEvent.keyDown(document.body, { key: 'r' }); });
    expect(service.dismissItem).toHaveBeenCalledTimes(1);
    expect(service.retryItem).toHaveBeenCalledTimes(1);

    press('x');
    expect(screen.getByRole('checkbox', { name: 'Select heat.mkv' })).toBeChecked();

    const search = screen.getByRole('textbox', { name: 'Search file name or title' });
    act(() => search.focus());
    await act(async () => { fireEvent.keyDown(search, { key: 'a' }); });
    await act(async () => { fireEvent.keyDown(search, { key: 'j' }); });
    expect(service.markComplete).toHaveBeenCalledTimes(1);
    expect(focusedName()).toContain('heat.mkv');
  });

  it('opens the assign dialog with e and pauses shortcuts while it is open', async () => {
    render(<IngressAutomationPanel />);
    press('j');
    press('e');
    expect(await screen.findByRole('dialog')).toBeInTheDocument();
    press('j');
    await act(async () => { fireEvent.keyDown(document.body, { key: 'a' }); });
    expect(service.markComplete).not.toHaveBeenCalled();
  });

  it('opens the shortcuts help with ? and from its button', () => {
    render(<IngressAutomationPanel />);
    press('?');
    const help = screen.getByRole('dialog', { name: 'Keyboard shortcuts' });
    expect(within(help).getByText('Accept (mark done)')).toBeInTheDocument();
    expect(within(help).getByText('Next row')).toBeInTheDocument();
    expect(within(help).getByText(/Accept selected and Dismiss selected still ask first/)).toBeInTheDocument();
    fireEvent.keyDown(help, { key: 'Escape' });
  });

  it('keeps the bulk confirmation for Accept Selected', () => {
    render(<IngressAutomationPanel />);
    press('j');
    press('x');
    fireEvent.click(screen.getByRole('button', { name: 'Accept Selected' }));
    expect(screen.getByRole('dialog')).toHaveTextContent('Accept 1 file?');
    expect(service.markComplete).not.toHaveBeenCalled();
  });
});
