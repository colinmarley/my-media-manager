import React from 'react';
import { act, fireEvent, render, renderHook } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import useListShortcuts from '@/hooks/shell/useListShortcuts';

const press = (key: string, target: EventTarget = document.body, init: KeyboardEventInit = {}) =>
  act(() => { fireEvent.keyDown(target as Element, { key, ...init }); });

describe('useListShortcuts', () => {
  it('moves, runs actions on the highlighted row and opens help with ?', () => {
    const run = vi.fn();
    const { result } = renderHook(() => useListShortcuts({ count: 3, shortcuts: [{ keys: ['a'], label: 'Accept', run }] }));

    press('a');
    expect(run).not.toHaveBeenCalled(); // nothing highlighted yet
    press('j');
    press('j');
    expect(result.current.focusedIndex).toBe(1);
    press('a');
    expect(run).toHaveBeenCalledWith(1);
    press('a', document.body, { ctrlKey: true });
    expect(run).toHaveBeenCalledTimes(1);

    press('?');
    expect(result.current.helpOpen).toBe(true);
  });

  it('hands "next" at the last row and "previous" at the first to the page', () => {
    const onPastEnd = vi.fn(() => true);
    const onPastStart = vi.fn(() => false);
    const { result } = renderHook(() => useListShortcuts({ count: 2, shortcuts: [], onPastEnd, onPastStart }));
    press('ArrowDown');
    press('ArrowDown');
    press('ArrowDown');
    expect(onPastEnd).toHaveBeenCalledTimes(1);
    expect(result.current.focusedIndex).toBe(1);
    press('ArrowUp');
    press('ArrowUp');
    expect(onPastStart).toHaveBeenCalledTimes(1);
    expect(result.current.focusedIndex).toBe(0);
  });

  it('keeps the position when rows leave, and is off when disabled', () => {
    const { result, rerender } = renderHook(({ count, enabled }) => useListShortcuts({ count, enabled, shortcuts: [] }), {
      initialProps: { count: 3, enabled: true },
    });
    press('j');
    press('j');
    press('j');
    expect(result.current.focusedIndex).toBe(2);
    rerender({ count: 2, enabled: true });
    expect(result.current.focusedIndex).toBe(1);
    rerender({ count: 2, enabled: false });
    press('k');
    expect(result.current.focusedIndex).toBe(1);
  });

  it('leaves Enter on a focused button to the button', () => {
    const run = vi.fn();
    const Harness = () => {
      const shortcuts = useListShortcuts({ count: 1, shortcuts: [{ keys: ['Enter'], label: 'Open', run }] });
      return <button type="button" onClick={() => shortcuts.setFocusedIndex(0)}>Row</button>;
    };
    const { getByRole } = render(<Harness />);
    const button = getByRole('button');
    fireEvent.click(button);
    press('Enter', button);
    expect(run).not.toHaveBeenCalled();
    press('Enter');
    expect(run).toHaveBeenCalledWith(0);
  });
});
