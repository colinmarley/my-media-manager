'use client';

import { useEffect, useRef, useState } from 'react';
import { shouldIgnoreListShortcut } from '@/utils/keyboard';

/** One row action: the keys that run it and what the help popover calls it. */
export interface ListShortcut {
  /** `KeyboardEvent.key` values, e.g. ['a'] or ['e', 'Enter']. */
  keys: string[];
  label: string;
  /** Runs on the focused row; return false when the row does not offer the action. */
  run: (index: number) => void | boolean;
}

/** What the help popover lists: the move keys, the actions, then "?". */
export interface ShortcutHelpEntry {
  keys: string[];
  label: string;
}

export const MOVE_SHORTCUTS: ShortcutHelpEntry[] = [
  { keys: ['j', '↓'], label: 'Next row' },
  { keys: ['k', '↑'], label: 'Previous row' },
];

export const HELP_SHORTCUT: ShortcutHelpEntry = { keys: ['?'], label: 'Show these shortcuts' };

const NEXT_KEYS = new Set(['j', 'ArrowDown']);
const PREVIOUS_KEYS = new Set(['k', 'ArrowUp']);

interface Options {
  /** Rows on screen. */
  count: number;
  shortcuts: ListShortcut[];
  enabled?: boolean;
  /** Called on "next" at the last row; return true when it moved on (a next page). */
  onPastEnd?: () => boolean;
  /** Called on "previous" at the first row; return true when it moved back. */
  onPastStart?: () => boolean;
}

const pressesAControl = (event: KeyboardEvent) => {
  const target = event.target as Element | null;
  return Boolean(target && typeof target.closest === 'function' && target.closest('button, a[href], [role="button"]'));
};

/**
 * j / k (and the arrow keys) move a highlighted row; letter keys run that row's actions;
 * `?` opens the help. Nothing fires while someone types in a field or a dialog or menu is open,
 * and Enter on a focused button stays that button's.
 */
export default function useListShortcuts({ count, shortcuts, enabled = true, onPastEnd, onPastStart }: Options) {
  const [focusedIndex, setFocusedIndex] = useState(-1);
  const [helpOpen, setHelpOpen] = useState(false);
  const state = useRef({ count, shortcuts, focusedIndex, onPastEnd, onPastStart });
  state.current = { count, shortcuts, focusedIndex, onPastEnd, onPastStart };

  // Rows come and go (an accepted file leaves the list): stay on the same position.
  useEffect(() => {
    setFocusedIndex((current) => (current >= count ? count - 1 : current));
  }, [count]);

  useEffect(() => {
    if (!enabled) return undefined;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === '?' && !event.ctrlKey && !event.metaKey && !event.altKey) {
        if (shouldIgnoreListShortcut(event)) return;
        event.preventDefault();
        setHelpOpen(true);
        return;
      }
      if (shouldIgnoreListShortcut(event)) return;
      const { count: rows, shortcuts: actions, focusedIndex: index } = state.current;

      if (NEXT_KEYS.has(event.key)) {
        if (rows === 0) return;
        event.preventDefault();
        if (index >= rows - 1 && state.current.onPastEnd?.()) return;
        setFocusedIndex(Math.min(rows - 1, index + 1));
        return;
      }
      if (PREVIOUS_KEYS.has(event.key)) {
        if (rows === 0) return;
        event.preventDefault();
        if (index <= 0 && index !== -1 && state.current.onPastStart?.()) return;
        setFocusedIndex(index === -1 ? 0 : Math.max(0, index - 1));
        return;
      }

      if (index < 0 || index >= rows) return;
      if ((event.key === 'Enter' || event.key === ' ') && pressesAControl(event)) return;
      const action = actions.find((shortcut) => shortcut.keys.includes(event.key));
      if (!action) return;
      event.preventDefault();
      action.run(index);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [enabled]);

  return { focusedIndex, setFocusedIndex, helpOpen, setHelpOpen };
}

/** Keep the highlighted row in view. `rowSelector` finds it inside `container`. */
export function scrollFocusedRowIntoView(container: HTMLElement | null, rowSelector = '[data-focused="true"]') {
  const row = container?.querySelector<HTMLElement>(rowSelector);
  row?.scrollIntoView?.({ block: 'nearest' });
}
