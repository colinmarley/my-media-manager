'use client';

import { useEffect, useMemo, useState } from 'react';
import { clampPage, pageRows, sortRows, type SortDirection, type SortValue } from '@/utils/listSort';

export const TABLE_PAGE_SIZE_OPTIONS = [25, 50, 100];

interface Options<K extends string> {
  initialKey: K;
  initialDirection?: SortDirection;
  initialPerPage?: number;
  /** Changing any of these goes back to the first page (filters, a different tab). */
  resetOn?: unknown[];
}

/**
 * Column sorting and paging for a table whose rows are all loaded. Clicking the sorted column
 * again flips its direction; another column starts ascending.
 */
export default function useSortedPage<T, K extends string>(
  rows: readonly T[],
  columns: Record<K, (row: T) => SortValue>,
  { initialKey, initialDirection = 'asc', initialPerPage = TABLE_PAGE_SIZE_OPTIONS[0], resetOn = [] }: Options<K>,
) {
  const [sortKey, setSortKey] = useState<K>(initialKey);
  const [direction, setDirection] = useState<SortDirection>(initialDirection);
  const [page, setPage] = useState(0);
  const [perPage, setPerPage] = useState(initialPerPage);

  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => setPage(0), [sortKey, direction, perPage, ...resetOn]);

  const getter = columns[sortKey];
  const sorted = useMemo(() => sortRows(rows, getter, direction), [rows, getter, direction]);
  const currentPage = clampPage(page, sorted.length, perPage);
  const pageItems = useMemo(() => pageRows(sorted, currentPage, perPage), [sorted, currentPage, perPage]);

  const toggleSort = (key: K) => {
    if (key === sortKey) {
      setDirection((current) => (current === 'asc' ? 'desc' : 'asc'));
    } else {
      setSortKey(key);
      setDirection('asc');
    }
  };

  return {
    sortKey,
    direction,
    toggleSort,
    page: currentPage,
    setPage,
    perPage,
    setPerPage: (next: number) => {
      setPerPage(next);
      setPage(0);
    },
    sorted,
    pageItems,
    total: sorted.length,
  };
}
