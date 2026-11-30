/**
 * Pure helpers for the top bar's search: where each result opens, the line under its name, and
 * the flat order the arrow keys walk through.
 */
import { locationHref } from '@/service/catalog/StorageLocationService';
import { formatStorageLocation } from '@/utils/storageLocation';
import type { SearchGroup, SearchResult } from './SearchService';

const TITLE_TYPE_LABELS: Record<string, string> = {
  movie: 'Movie',
  series: 'Show',
  documentary: 'Documentary',
  live_performance: 'Live performance',
  home_video: 'Home video',
  needs_review: 'Needs a second look',
};

/** Where the Library files list lives (the Titles page's last tab). */
export const LIBRARY_FILES_HREF = '/titles?tab=files';

const titleHref = (mediaType: string, id: string) => `/titles/${encodeURIComponent(mediaType)}/${encodeURIComponent(id)}`;

/** The existing page for a result. */
export function searchResultHref(result: SearchResult): string {
  switch (result.kind) {
    case 'title':
      return titleHref(result.mediaType, result.id);
    case 'disc':
      return `/discs/discs/${encodeURIComponent(result.id)}`;
    case 'tape':
      return `/discs/tapes/${encodeURIComponent(result.id)}`;
    case 'location':
      return locationHref(result.storageType, result.storageId);
    case 'file':
      // A file is shown on its title's Files tab; failing that, on its disc or tape, the Inbox
      // while it waits in the ingest folder, or the Library files list.
      if (result.title) return titleHref(result.title.mediaType, result.title.id);
      if (result.discId) return `/discs/discs/${encodeURIComponent(result.discId)}`;
      if (result.tapeId) return `/discs/tapes/${encodeURIComponent(result.tapeId)}`;
      if (result.location === 'ingest') return '/inbox';
      return LIBRARY_FILES_HREF;
    default:
      return '/dashboard';
  }
}

/** The name shown for a result. */
export function searchResultLabel(result: SearchResult): string {
  switch (result.kind) {
    case 'file':
      return result.fileName;
    case 'location':
      return result.name ? `${result.name}` : `${result.storageType} ${result.storageId}`;
    default:
      return result.title;
  }
}

const join = (parts: Array<string | null | undefined | false>) => parts.filter(Boolean).join(' · ');

const episodeLabel = (season: number | null, episode: number | null) =>
  season !== null && episode !== null
    ? `S${String(season).padStart(2, '0')}E${String(episode).padStart(2, '0')}`
    : null;

/** The short line under a result's name. */
export function searchResultDetail(result: SearchResult): string {
  switch (result.kind) {
    case 'title':
      return join([TITLE_TYPE_LABELS[result.mediaType] ?? 'Title', result.year]);
    case 'disc':
      return join([result.format || 'Disc', formatStorageLocation(result)]);
    case 'tape':
      return join([
        result.tapeType ? result.tapeType.replace(/_/g, '-').toUpperCase() : 'Tape',
        result.tapeLabel,
        formatStorageLocation(result),
      ]);
    case 'location':
      return result.name ? `${result.storageType} ${result.storageId}` : result.storageType;
    case 'file':
      return join([
        result.title ? result.title.title : result.location === 'ingest' ? 'In the Inbox' : 'No title yet',
        episodeLabel(result.seasonNumber, result.episodeNumber),
        result.missing && 'File missing',
      ]);
    default:
      return '';
  }
}

/** A stable key per result, also used as the option's DOM id. */
export function searchResultKey(result: SearchResult): string {
  if (result.kind === 'location') return `location-${result.storageType}-${result.storageId}`;
  return `${result.kind}-${result.id}`;
}

/** Every result in display order: what ArrowUp / ArrowDown move through. */
export function flattenSearchGroups(groups: SearchGroup[]): SearchResult[] {
  return groups.flatMap((group) => group.items);
}

/** The next highlighted index for an arrow key, wrapping at both ends; -1 when there is nothing. */
export function moveSearchIndex(current: number, delta: 1 | -1, count: number): number {
  if (count <= 0) return -1;
  if (current < 0) return delta > 0 ? 0 : count - 1;
  return (current + delta + count) % count;
}
