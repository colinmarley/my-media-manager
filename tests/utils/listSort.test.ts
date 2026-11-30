import { act, renderHook } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import useSortedPage from '@/hooks/catalog/useSortedPage';
import { sortTitleCards } from '@/app/titles/_components/titleSort';
import type { LibraryMediaWithComputed } from '@/app/titles/_components/libraryHelpers';
import {
  clampPage, compareValues, lastPage, pageRows, readStoredChoice, sortRows, storeChoice, titleSortKey, yearOf,
} from '@/utils/listSort';

describe('sortRows', () => {
  const rows = [
    { name: 'disc 10', n: 3 },
    { name: 'Disc 2', n: null },
    { name: '', n: 1 },
    { name: 'alpha', n: 3 },
  ];

  it('sorts text naturally and case-insensitively, empty values last in both directions', () => {
    expect(sortRows(rows, (r) => r.name).map((r) => r.name)).toEqual(['alpha', 'Disc 2', 'disc 10', '']);
    expect(sortRows(rows, (r) => r.name, 'desc').map((r) => r.name)).toEqual(['disc 10', 'Disc 2', 'alpha', '']);
  });

  it('sorts numbers by size and keeps ties in their order', () => {
    expect(sortRows(rows, (r) => r.n).map((r) => r.name)).toEqual(['', 'disc 10', 'alpha', 'Disc 2']);
    expect(sortRows(rows, (r) => r.n, 'desc').map((r) => r.name)).toEqual(['disc 10', 'alpha', '', 'Disc 2']);
    expect(compareValues(2, 10)).toBeLessThan(0);
  });

  it('does not change the input', () => {
    const copy = [...rows];
    sortRows(rows, (r) => r.name, 'desc');
    expect(rows).toEqual(copy);
  });
});

describe('paging', () => {
  it('slices pages and pulls a page past the end back', () => {
    const rows = Array.from({ length: 7 }, (_, i) => i);
    expect(pageRows(rows, 0, 3)).toEqual([0, 1, 2]);
    expect(pageRows(rows, 2, 3)).toEqual([6]);
    expect(pageRows(rows, 9, 3)).toEqual([6]);
    expect(lastPage(0, 25)).toBe(0);
    expect(lastPage(50, 25)).toBe(1);
    expect(clampPage(-1, 10, 5)).toBe(0);
  });
});

describe('titles', () => {
  it('files titles without a leading article and reads the year', () => {
    expect(titleSortKey('The Thing')).toBe('Thing');
    expect(titleSortKey('A Quiet Place')).toBe('Quiet Place');
    expect(titleSortKey('Anastasia')).toBe('Anastasia');
    expect(titleSortKey('The')).toBe('The');
    expect(yearOf('1999-03-31')).toBe(1999);
    expect(yearOf('2004–2010')).toBe(2004);
    expect(yearOf('N/A')).toBeNull();
  });

  const card = (title: string, year: string, fileCount: number) => ({
    media: { title, releaseDate: year },
    mediaType: 'movie',
    mediaId: title,
    fileCount,
    hasLocalFolder: false,
    inLibrary: false,
  }) as unknown as LibraryMediaWithComputed;

  const cards = [card('The Thing', '1982', 1), card('Alien', '1979', 3), card('Heat', 'N/A', 0), card('Aliens', '1986', 3)];
  const titles = (sorted: LibraryMediaWithComputed[]) => sorted.map((c) => c.media.title);

  it('sorts title cards by each option', () => {
    expect(titles(sortTitleCards(cards, 'title_asc'))).toEqual(['Alien', 'Aliens', 'Heat', 'The Thing']);
    expect(titles(sortTitleCards(cards, 'title_desc'))).toEqual(['The Thing', 'Heat', 'Aliens', 'Alien']);
    expect(titles(sortTitleCards(cards, 'year_desc'))).toEqual(['Aliens', 'The Thing', 'Alien', 'Heat']);
    expect(titles(sortTitleCards(cards, 'year_asc'))).toEqual(['Alien', 'The Thing', 'Aliens', 'Heat']);
    expect(titles(sortTitleCards(cards, 'files_desc'))).toEqual(['Alien', 'Aliens', 'The Thing', 'Heat']);
  });
});

describe('stored choices', () => {
  it('reads back only an allowed value', () => {
    storeChoice('test.sort', 'year_desc');
    expect(readStoredChoice('test.sort', ['title_asc', 'year_desc'] as const)).toBe('year_desc');
    storeChoice('test.sort', 'bogus');
    expect(readStoredChoice('test.sort', ['title_asc'] as const)).toBeNull();
  });
});

describe('useSortedPage', () => {
  const COLUMNS = { name: (r: { name: string; size: number }) => r.name, size: (r: { name: string; size: number }) => r.size };
  const rows = Array.from({ length: 30 }, (_, i) => ({ name: `Item ${i + 1}`, size: 30 - i }));

  it('sorts by a column, flips on a second click and pages the result', () => {
    const { result } = renderHook(() => useSortedPage(rows, COLUMNS, { initialKey: 'name', initialPerPage: 25 }));
    expect(result.current.pageItems).toHaveLength(25);
    expect(result.current.pageItems[0].name).toBe('Item 1');
    expect(result.current.pageItems[1].name).toBe('Item 2');

    act(() => result.current.setPage(1));
    expect(result.current.pageItems.map((r) => r.name)).toEqual(['Item 26', 'Item 27', 'Item 28', 'Item 29', 'Item 30']);

    act(() => result.current.toggleSort('name'));
    expect(result.current.direction).toBe('desc');
    expect(result.current.page).toBe(0); // a new order starts on the first page
    expect(result.current.pageItems[0].name).toBe('Item 30');

    act(() => result.current.toggleSort('size'));
    expect(result.current.sortKey).toBe('size');
    expect(result.current.direction).toBe('asc');
    expect(result.current.pageItems[0].size).toBe(1);
  });

  it('goes back to the first page when a filter changes', () => {
    const { result, rerender } = renderHook(
      ({ filter }) => useSortedPage(rows, COLUMNS, { initialKey: 'name', initialPerPage: 25, resetOn: [filter] }),
      { initialProps: { filter: 'a' } },
    );
    act(() => result.current.setPage(1));
    expect(result.current.page).toBe(1);
    rerender({ filter: 'b' });
    expect(result.current.page).toBe(0);
  });
});
