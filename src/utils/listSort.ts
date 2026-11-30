/**
 * Client-side sorting and paging for lists that are already loaded whole (Titles, Discs & Tapes,
 * the Inbox's flat list). Sorting is stable, and an empty value sorts last in either direction.
 */

export type SortDirection = 'asc' | 'desc';

export type SortValue = string | number | null | undefined;

const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });

const isEmpty = (value: SortValue) => value === null || value === undefined || value === '';

/** Ascending comparison of two values: numbers by size, text by a natural, case-insensitive order. */
export function compareValues(a: SortValue, b: SortValue): number {
  if (typeof a === 'number' && typeof b === 'number') return a - b;
  return collator.compare(String(a), String(b));
}

/** A copy of `rows` sorted by `value`; ties keep their order and empty values go last. */
export function sortRows<T>(rows: readonly T[], value: (row: T) => SortValue, direction: SortDirection = 'asc'): T[] {
  const sign = direction === 'desc' ? -1 : 1;
  return rows
    .map((row, index) => ({ row, index, key: value(row) }))
    .sort((a, b) => {
      const aEmpty = isEmpty(a.key);
      const bEmpty = isEmpty(b.key);
      if (aEmpty || bEmpty) return aEmpty === bEmpty ? a.index - b.index : aEmpty ? 1 : -1;
      return sign * compareValues(a.key, b.key) || a.index - b.index;
    })
    .map(({ row }) => row);
}

/** The last page that still has rows (0 for an empty list). */
export function lastPage(total: number, perPage: number): number {
  return Math.max(0, Math.ceil(total / Math.max(1, perPage)) - 1);
}

/** `page`, pulled back onto the last page when the list got shorter. */
export function clampPage(page: number, total: number, perPage: number): number {
  return Math.min(Math.max(0, page), lastPage(total, perPage));
}

/** The rows on one page. */
export function pageRows<T>(rows: readonly T[], page: number, perPage: number): T[] {
  const start = clampPage(page, rows.length, perPage) * perPage;
  return rows.slice(start, start + perPage);
}

const LEADING_ARTICLE = /^(the|a|an)\s+/i;

/** A title as it is filed: "The Thing" sorts under T for "Thing". */
export function titleSortKey(title: string | null | undefined): string {
  const trimmed = (title ?? '').trim();
  const stripped = trimmed.replace(LEADING_ARTICLE, '');
  return stripped || trimmed;
}

/** The first four-digit year in a label such as "1999", "1999-03-31" or "2004–2010"; null when none. */
export function yearOf(label: string | null | undefined): number | null {
  const match = /\b(\d{4})\b/.exec(label ?? '');
  return match ? Number(match[1]) : null;
}

/** Read a remembered choice; null when storage is unavailable or the value is not allowed. */
export function readStoredChoice<T extends string>(key: string, allowed: readonly T[]): T | null {
  try {
    const value = window.localStorage.getItem(key);
    return value && (allowed as readonly string[]).includes(value) ? (value as T) : null;
  } catch {
    return null;
  }
}

export function storeChoice(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    // Remembering the choice is a convenience only.
  }
}
