/**
 * Display rules for the Inbox's "Rips to confirm" list: ripped titles held until a person says
 * what each one is (an episode, or a kind of extra) and the name it is filed under.
 */
import {
  EXTRAS_CATEGORIES,
  EXTRAS_CATEGORY_FOLDERS,
  EXTRAS_CATEGORY_LABELS,
} from '@/types/disc-ripper/DiscRipper.type';
import { ExtraCategoryInfo, PendingExtra } from '@/types/library/ExtrasReview.type';

/** The app's own list of extras types, used when the server's list cannot be read. */
export const LOCAL_CATEGORY_INFO: ExtraCategoryInfo[] = EXTRAS_CATEGORIES.map((category) => ({
  category,
  label: EXTRAS_CATEGORY_LABELS[category],
  folder: EXTRAS_CATEGORY_FOLDERS[category],
}));

export const isHeldRip = (item: PendingExtra): boolean => item.source === 'rip';

/** "Burn Notice (2007)", or the file name when the title is unknown. */
export function titleWithYear(item: Pick<PendingExtra, 'title' | 'year'>): string | null {
  if (!item.title) return null;
  return item.year ? `${item.title} (${item.year})` : item.title;
}

export interface HeldGroup {
  key: string;
  /** "Burn Notice (2007)" */
  label: string;
  items: PendingExtra[];
}

/** One group per rip (one disc), in the order the server lists them; rows keep the server's disc order. */
export function groupHeldItems(items: PendingExtra[]): HeldGroup[] {
  const groups = new Map<string, HeldGroup>();
  for (const item of items) {
    if (!isHeldRip(item)) continue;
    const key = item.ripId ? `rip:${item.ripId}` : `title:${item.title ?? ''}:${item.year ?? ''}`;
    let group = groups.get(key);
    if (!group) {
      group = { key, label: titleWithYear(item) ?? 'Unknown title', items: [] };
      groups.set(key, group);
    }
    group.items.push(item);
  }
  return [...groups.values()];
}

/** Which show a held title belongs to, so titles from several discs of it can be compared. */
const seriesKey = (item: PendingExtra): string =>
  String(item.tmdbId || item.imdbId || `${item.title ?? ''}|${item.year ?? ''}`);

const episodeSpan = (item: PendingExtra): [number, number] | null => {
  if (item.kind !== 'episode' || item.episode == null) return null;
  const end = item.episodeEnd != null && item.episodeEnd > item.episode ? item.episodeEnd : item.episode;
  return [item.episode, end];
};

/**
 * For each held episode, the other held titles of the same show set to the same episode (or an
 * overlapping double episode) of the same season.
 */
export function duplicateEpisodes(items: PendingExtra[]): Map<string, PendingExtra[]> {
  const episodes = items.filter((item) => isHeldRip(item) && episodeSpan(item) && item.season != null);
  const clashes = new Map<string, PendingExtra[]>();
  for (const item of episodes) {
    const [start, end] = episodeSpan(item)!;
    const others = episodes.filter((other) => {
      if (other.id === item.id || seriesKey(other) !== seriesKey(item) || other.season !== item.season) return false;
      const [otherStart, otherEnd] = episodeSpan(other)!;
      return otherStart <= end && start <= otherEnd;
    });
    if (others.length) clashes.set(item.id, others);
  }
  return clashes;
}

/** Why a held title cannot be confirmed yet, or null when it can. */
export function notReadyReason(item: PendingExtra): string | null {
  if (item.kind === 'episode') {
    if (item.season == null || item.episode == null) return 'Choose the season and episode first.';
    return null;
  }
  if (!item.category) return 'Choose the type of extra first.';
  return null;
}

export const splitPath = (path: string): { folder: string; file: string } => {
  const parts = path.split(/[\\/]/);
  const file = parts.pop() ?? path;
  return { folder: parts.length ? `${parts.join('/')}/` : '', file };
};

export const baseName = (path: string): string => splitPath(path).file || path;

export const withoutExtension = (fileName: string): string => fileName.replace(/\.[A-Za-z0-9]{1,6}$/, '');

/** "E05 - Pilot" */
export const episodeOptionLabel = (episodeNumber: number, title?: string | null): string =>
  `E${String(episodeNumber).padStart(2, '0')}${title ? ` - ${title}` : ''}`;
