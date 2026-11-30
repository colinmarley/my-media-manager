'use client';

import { useEffect, useRef } from 'react';
import type { IngressQueueItem } from '@/service/ingress/IngressAutomationService';
import { isQueueItemSelectable } from '@/service/ingress/ingressQueueModel';
import useListShortcuts, { scrollFocusedRowIntoView } from '@/hooks/shell/useListShortcuts';

/** The flat list's own actions, as the help popover lists them (the move keys and ? are added). */
export const INBOX_SHORTCUT_HELP = [
  { keys: ['a'], label: 'Accept (mark done)' },
  { keys: ['d'], label: 'Dismiss' },
  { keys: ['e', 'Enter'], label: 'Assign manually' },
  { keys: ['r'], label: 'Retry' },
  { keys: ['x'], label: 'Select or unselect' },
];

type Params = {
  /** The rows on the current page. */
  rows: IngressQueueItem[];
  /** Files that pass the filters, over all pages. */
  listedCount: number;
  page: number;
  rowsPerPage: number;
  setPage: (page: number) => void;
  /** A batch or a dialog is in progress: row actions wait. */
  busy: boolean;
  enabled: boolean;
  onAccept: (itemId: string) => void;
  onDismiss: (itemId: string) => void;
  onAssign: (itemIds: string[]) => void;
  onRetry: (itemId: string) => void;
  onToggleSelection: (itemId: string, shiftKey: boolean) => void;
  /** Changing any of these goes back to the first page (the filters). */
  resetOn: unknown[];
};

/**
 * Keyboard shortcuts for the Inbox's flat list: the same single-row actions as the row's icons,
 * offered only where the row offers them. j past the last row goes on to the next page.
 */
export default function useIngressQueueShortcuts({
  rows, listedCount, page, rowsPerPage, setPage, busy, enabled,
  onAccept, onDismiss, onAssign, onRetry, onToggleSelection, resetOn,
}: Params) {
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => setPage(0), resetOn);

  const lastPageIndex = Math.max(0, Math.ceil(listedCount / Math.max(1, rowsPerPage)) - 1);
  const rowWith = (index: number, allowed: (item: IngressQueueItem) => boolean) => {
    const item = rows[index];
    return !busy && item && allowed(item) ? item : null;
  };

  const shortcuts = useListShortcuts({
    count: rows.length,
    enabled,
    shortcuts: [
      {
        keys: ['a'],
        label: 'Accept',
        run: (index) => {
          const item = rowWith(index, (i) => i.status === 'needs_review' || i.status === 'auto_assigned');
          if (item) onAccept(item.id);
          return Boolean(item);
        },
      },
      {
        keys: ['d'],
        label: 'Dismiss',
        run: (index) => {
          const item = rowWith(index, (i) => i.status === 'needs_review');
          if (item) onDismiss(item.id);
          return Boolean(item);
        },
      },
      {
        keys: ['e', 'Enter'],
        label: 'Assign manually',
        run: (index) => {
          const item = rowWith(index, (i) => i.status === 'needs_review' || i.status === 'failed');
          if (item) onAssign([item.id]);
          return Boolean(item);
        },
      },
      {
        keys: ['r'],
        label: 'Retry',
        run: (index) => {
          const item = rowWith(index, (i) => i.status === 'needs_review' || i.status === 'failed');
          if (item) onRetry(item.id);
          return Boolean(item);
        },
      },
      {
        keys: ['x'],
        label: 'Select',
        run: (index) => {
          const item = rowWith(index, isQueueItemSelectable);
          if (item) onToggleSelection(item.id, false);
          return Boolean(item);
        },
      },
    ],
    onPastEnd: () => {
      if (page >= lastPageIndex) return false;
      setPage(page + 1);
      shortcuts.setFocusedIndex(0);
      return true;
    },
    onPastStart: () => {
      if (page <= 0) return false;
      setPage(page - 1);
      shortcuts.setFocusedIndex(rowsPerPage - 1);
      return true;
    },
  });

  const listRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (shortcuts.focusedIndex >= 0) scrollFocusedRowIntoView(listRef.current);
  }, [shortcuts.focusedIndex, page]);

  return { ...shortcuts, listRef };
}
