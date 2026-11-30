import { sortRows, titleSortKey, yearOf } from '@/utils/listSort';
import { getTitleYearLabel, type LibraryMediaWithComputed } from './libraryHelpers';

export const TITLE_SORTS = ['title_asc', 'title_desc', 'year_desc', 'year_asc', 'files_desc'] as const;
export type TitleSort = (typeof TITLE_SORTS)[number];

export const TITLE_SORT_LABELS: Record<TitleSort, string> = {
  title_asc: 'Title A–Z',
  title_desc: 'Title Z–A',
  year_desc: 'Newest first',
  year_asc: 'Oldest first',
  files_desc: 'Most files',
};

export const DEFAULT_TITLE_SORT: TitleSort = 'title_asc';
export const TITLE_SORT_STORAGE_KEY = 'titles.sort';
export const TITLE_PAGE_SIZE_OPTIONS = [24, 48, 96, 192];
export const DEFAULT_TITLE_PAGE_SIZE = 48;

const byTitle = (item: LibraryMediaWithComputed) => titleSortKey(item.media.title);

/** The cards in the chosen order. Year and file-count sorts fall back to the title for ties. */
export function sortTitleCards(cards: readonly LibraryMediaWithComputed[], sort: TitleSort): LibraryMediaWithComputed[] {
  const alphabetical = sortRows(cards, byTitle, 'asc');
  switch (sort) {
    case 'title_desc':
      return sortRows(cards, byTitle, 'desc');
    case 'year_desc':
      return sortRows(alphabetical, (item) => yearOf(getTitleYearLabel(item.media)), 'desc');
    case 'year_asc':
      return sortRows(alphabetical, (item) => yearOf(getTitleYearLabel(item.media)), 'asc');
    case 'files_desc':
      return sortRows(alphabetical, (item) => item.fileCount, 'desc');
    case 'title_asc':
    default:
      return alphabetical;
  }
}
