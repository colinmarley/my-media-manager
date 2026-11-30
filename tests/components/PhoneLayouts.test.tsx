/**
 * U17: under 600 px Discs & Tapes, the Inbox list and To-Do show each row as a card, with the
 * same actions, selection, paging and keyboard-focus highlight. jsdom has no layout, so the
 * width is set through a matchMedia stub (what MUI's useMediaQuery reads).
 */
import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';

import TodoItemTable from '@/app/todo/_components/TodoItemTable';
import IngressQueueCard from '@/app/inbox/_components/ingress/IngressQueueCard';
import type { IngressQueueItem } from '@/service/ingress/IngressAutomationService';
import { attentionItem } from '../utils/attentionFixtures';

const setWidth = (width: number) => {
  window.matchMedia = vi.fn().mockImplementation((query: string) => {
    const max = /max-width:\s*([\d.]+)px/.exec(query);
    const min = /min-width:\s*([\d.]+)px/.exec(query);
    const matches = (!max || width <= Number(max[1])) && (!min || width >= Number(min[1]));
    return {
      matches, media: query, onchange: null,
      addListener: vi.fn(), removeListener: vi.fn(), addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn(),
    };
  }) as unknown as typeof window.matchMedia;
};

const originalMatchMedia = window.matchMedia;
afterEach(() => { window.matchMedia = originalMatchMedia; });

describe('To-Do at phone width', () => {
  const items = [
    attentionItem({ id: 'needs_rename:media_file:f1', subjectId: 'f1', title: 'Rename a.mkv' }),
    attentionItem({ id: 'needs_rename:media_file:f2', subjectId: 'f2', title: 'Rename b.mkv', mediaTitle: 'Alien', mediaId: 'm2' }),
  ];
  const renderTable = (props: Partial<React.ComponentProps<typeof TodoItemTable>> = {}) => {
    const handlers = { onToggle: vi.fn(), onToggleAll: vi.fn(), onAction: vi.fn(), onDismiss: vi.fn(), onFocusRow: vi.fn() };
    render(
      <TodoItemTable
        items={items} label="Needs renaming" selectable={() => true} selected={new Set(['needs_rename:media_file:f2'])}
        focusedIndex={0} {...handlers} {...props}
      />,
    );
    return handlers;
  };

  it('shows cards, not a table, with the item first and the same actions', async () => {
    setWidth(375);
    const handlers = renderTable();
    await waitFor(() => expect(screen.queryByRole('table')).toBeNull());
    const list = screen.getByRole('list', { name: 'Needs renaming' });
    const cards = within(list).getAllByRole('listitem');
    expect(cards).toHaveLength(2);
    expect(cards[0].textContent?.startsWith('Rename a.mkv')).toBe(true);
    expect(within(cards[1]).getByRole('link', { name: 'Alien' })).toBeInTheDocument();
    fireEvent.click(within(cards[0]).getByRole('button', { name: 'Rename: Rename a.mkv' }));
    expect(handlers.onAction).toHaveBeenCalledWith(items[0], expect.objectContaining({ type: 'rename' }));
  });

  it('keeps selection and the keyboard focus highlight', async () => {
    setWidth(375);
    const handlers = renderTable();
    const cards = within(await screen.findByRole('list', { name: 'Needs renaming' })).getAllByRole('listitem');
    expect(cards[0]).toHaveAttribute('data-focused', 'true');
    expect(cards[1]).not.toHaveAttribute('data-focused');
    expect(within(cards[1]).getByRole('checkbox', { name: 'Select Rename b.mkv' })).toBeChecked();
    fireEvent.click(within(cards[0]).getByRole('checkbox', { name: 'Select Rename a.mkv' }));
    expect(handlers.onToggle).toHaveBeenCalledWith('needs_rename:media_file:f1');
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select all files' }));
    expect(handlers.onToggleAll).toHaveBeenCalledWith(['needs_rename:media_file:f1', 'needs_rename:media_file:f2'], true);
    fireEvent.click(cards[1]);
    expect(handlers.onFocusRow).toHaveBeenCalledWith(1);
  });

  it('keeps the table on a wide screen', () => {
    setWidth(1280);
    renderTable();
    expect(screen.getByRole('table', { name: 'Needs renaming' })).toBeInTheDocument();
  });
});

describe('Inbox list at phone width', () => {
  const makeItem = (id: string, status: string): IngressQueueItem => ({
    id, status, file_path: `/ingest/${id}.mkv`, file_name: `${id}.mkv`, attempts: 0, queued_at: 0,
    best_match: { title: 'Heat', year: 1995 } as never, confidence_score: 72,
  } as IngressQueueItem);
  const review = makeItem('review-1', 'needs_review');
  const auto = makeItem('auto-1', 'auto_assigned');

  const renderCard = () => {
    const props = {
      working: false, selectedQueueItemIds: ['auto-1'], selectableVisibleItems: [review, auto], selectedVisibleCount: 1,
      selectedAcceptCount: 0, selectedRejectCount: 0, selectedRetryCount: 0, visibleQueueItems: [review, auto],
      filteredQueueItemsCount: 30, queuePage: 0, queueRowsPerPage: 25, setQueuePage: vi.fn(), setQueueRowsPerPage: vi.fn(),
      onToggleSelectAllVisible: vi.fn(), onBulkAccept: vi.fn(), onBulkReject: vi.fn(), onBulkRetry: vi.fn(),
      onOpenAssignDialog: vi.fn(), onReclassify: vi.fn(), onRetry: vi.fn(), onMarkDone: vi.fn(), onMarkFailed: vi.fn(),
      onToggleItemSelection: vi.fn(), focusedIndex: 1, onFocusRow: vi.fn(),
    };
    render(<IngressQueueCard {...(props as never)} />);
    return props;
  };

  beforeEach(() => setWidth(375));

  it('shows one card per file with the file name first, the match and the row actions', async () => {
    const props = renderCard();
    await waitFor(() => expect(screen.queryByRole('table')).toBeNull());
    const cards = within(screen.getByRole('list', { name: 'Files' })).getAllByRole('listitem');
    expect(cards).toHaveLength(2);
    expect(cards[0].textContent?.startsWith('review-1.mkv')).toBe(true);
    expect(cards[0]).toHaveTextContent('Heat (1995)');
    fireEvent.click(within(cards[0]).getByRole('button', { name: 'Assign review-1.mkv' }));
    expect(props.onOpenAssignDialog).toHaveBeenCalledWith(['review-1']);
    fireEvent.click(within(cards[0]).getByRole('button', { name: 'Mark review-1.mkv done' }));
    expect(props.onMarkDone).toHaveBeenCalledWith('review-1');
    fireEvent.click(within(cards[0]).getByRole('button', { name: 'Dismiss review-1.mkv' }));
    expect(props.onMarkFailed).toHaveBeenCalledWith('review-1');
  });

  it('keeps selection, the focus highlight and paging', async () => {
    const props = renderCard();
    const cards = within(await screen.findByRole('list', { name: 'Files' })).getAllByRole('listitem');
    expect(cards[1]).toHaveAttribute('data-focused', 'true');
    expect(within(cards[1]).getByRole('checkbox', { name: 'Select auto-1.mkv' })).toBeChecked();
    fireEvent.click(within(cards[0]).getByRole('checkbox', { name: 'Select review-1.mkv' }));
    expect(props.onToggleItemSelection).toHaveBeenCalledWith('review-1', false);
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select all files' }));
    expect(props.onToggleSelectAllVisible).toHaveBeenCalled();
    fireEvent.click(screen.getByLabelText('Go to next page'));
    expect(props.setQueuePage).toHaveBeenCalledWith(1);
  });
});
