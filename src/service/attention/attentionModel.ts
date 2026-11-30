/**
 * Display rules for the To-Do list: what each kind is called, which action fixes an item,
 * where its links go, and how items group by title. No React state and no requests here.
 */
import type { SvgIconComponent } from '@mui/icons-material';
import {
  AlbumOutlined,
  AssignmentIndOutlined,
  ContentCopyOutlined,
  DriveFileRenameOutlineOutlined,
  HighQualityOutlined,
  LinkOffOutlined,
  PlaylistRemoveOutlined,
  ReportProblemOutlined,
  SpellcheckOutlined,
  SearchOffOutlined,
  TroubleshootOutlined,
} from '@mui/icons-material';

import type { StatusTone } from '@/theme/tokens';
import type { AttentionItem, AttentionKind, AttentionSeverity } from '@/types/attention/Attention.type';
import type { MediaFile } from '@/types/library/MediaFile.type';

export interface AttentionKindMeta {
  kind: AttentionKind;
  label: string;
  description: string;
  /** Empty state for the kind's tab. */
  emptyText: string;
  icon: SvgIconComponent;
  tone: StatusTone;
  order: number;
  /** Counted in the sidebar badge (`summary.total`). */
  inBadge: boolean;
}

export const ATTENTION_KINDS: AttentionKindMeta[] = [
  {
    kind: 'needs_assignment',
    label: 'Needs assignment',
    description: 'Files that are not matched to a movie or show yet.',
    emptyText: 'Nothing needs assignment',
    icon: AssignmentIndOutlined,
    tone: 'error',
    order: 0,
    inBadge: true,
  },
  {
    kind: 'needs_rename',
    label: 'Needs renaming',
    description: 'Files and folders that do not have their standard name yet.',
    emptyText: 'Nothing needs renaming',
    icon: DriveFileRenameOutlineOutlined,
    tone: 'warning',
    order: 1,
    inBadge: true,
  },
  {
    kind: 'needs_review',
    label: 'Needs a second look',
    description: 'Files that were flagged, matched with low confidence, or put somewhere unplanned.',
    emptyText: 'Nothing needs a second look',
    icon: TroubleshootOutlined,
    tone: 'warning',
    order: 2,
    inBadge: true,
  },
  {
    kind: 'possible_duplicate',
    label: 'Possible duplicates',
    description: 'Titles with two main features, and discs that look like they were entered twice (same barcode, or same title and format).',
    emptyText: 'Nothing looks like a duplicate',
    icon: ContentCopyOutlined,
    tone: 'warning',
    order: 3,
    inBadge: true,
  },
  {
    kind: 'missing_file',
    label: 'Missing files',
    description: 'Files the library knows about that are no longer on disk.',
    emptyText: 'No files are missing',
    icon: ReportProblemOutlined,
    tone: 'error',
    order: 4,
    inBadge: true,
  },
  {
    kind: 'no_disc_link',
    label: 'No source disc',
    description: 'Titles with a disc in the catalog whose files are not linked to it.',
    emptyText: 'Every title is linked to its disc',
    icon: LinkOffOutlined,
    tone: 'info',
    order: 5,
    inBadge: true,
  },
  {
    kind: 'missing_episodes',
    label: 'Missing episodes',
    description: 'Shows with episodes that have aired but have no file. Specials are not counted. Dismiss a show or a season you are not collecting.',
    emptyText: 'No episodes are missing',
    icon: PlaylistRemoveOutlined,
    tone: 'info',
    order: 6,
    inBadge: true,
  },
  {
    kind: 'name_check',
    label: 'Name check',
    description: 'What the last name check found: wrong episode and folder names, and specials or extras in the wrong folder.',
    emptyText: 'The last name check found nothing else',
    icon: SpellcheckOutlined,
    tone: 'neutral',
    order: 7,
    inBadge: false,
  },
  {
    kind: 'unprobed',
    label: 'No technical details',
    description: 'Files whose resolution, codecs and length have not been read yet.',
    emptyText: 'Every file has its technical details',
    icon: SearchOffOutlined,
    tone: 'neutral',
    order: 8,
    inBadge: false,
  },
  {
    kind: 'upgrade_candidate',
    label: 'Better copy owned',
    description: 'Titles whose files are DVD quality while you own a Blu-ray or 4K disc of them that is not ripped yet.',
    emptyText: 'No title has a better disc waiting to be ripped',
    icon: HighQualityOutlined,
    tone: 'neutral',
    order: 9,
    inBadge: false,
  },
  {
    kind: 'unripped_disc',
    label: 'Unripped discs',
    description: 'Discs in the catalog with no files ripped from them yet.',
    emptyText: 'Every disc has been ripped',
    icon: AlbumOutlined,
    tone: 'neutral',
    order: 10,
    inBadge: false,
  },
];

const META_BY_KIND = new Map(ATTENTION_KINDS.map((meta) => [meta.kind, meta]));

export const isAttentionKind = (value: string | null | undefined): value is AttentionKind =>
  Boolean(value) && META_BY_KIND.has(value as AttentionKind);

export function kindMeta(kind: AttentionKind): AttentionKindMeta {
  return META_BY_KIND.get(kind) ?? ATTENTION_KINDS[0];
}

export const SEVERITY_META: Record<AttentionSeverity, { label: string; tone: StatusTone }> = {
  high: { label: 'High', tone: 'error' },
  medium: { label: 'Medium', tone: 'warning' },
  low: { label: 'Low', tone: 'info' },
};

/** The first kind (in display order) with items, else the first kind. */
export function defaultKind(counts: Partial<Record<AttentionKind, number>> | null | undefined): AttentionKind {
  const withItems = ATTENTION_KINDS.find((meta) => (counts?.[meta.kind] ?? 0) > 0);
  return (withItems ?? ATTENTION_KINDS[0]).kind;
}

export function countByKind(items: AttentionItem[]): Record<AttentionKind, number> {
  const counts = Object.fromEntries(ATTENTION_KINDS.map((meta) => [meta.kind, 0])) as Record<AttentionKind, number>;
  for (const item of items) if (item.kind in counts) counts[item.kind] += 1;
  return counts;
}

/** Kinds with at least one item, in display order (Home tiles). */
export function kindsWithItems(counts: Partial<Record<AttentionKind, number>> | null | undefined): Array<AttentionKindMeta & { count: number }> {
  return ATTENTION_KINDS
    .map((meta) => ({ ...meta, count: counts?.[meta.kind] ?? 0 }))
    .filter((entry) => entry.count > 0);
}

// ---------------------------------------------------------------------------
// Links
// ---------------------------------------------------------------------------

export const TODO_PATH = '/todo';
export const INBOX_PATH = '/inbox';
/** The Inbox, showing the extras that wait for their type to be confirmed. */
export const INBOX_EXTRAS_PATH = '/inbox?view=extras';
export const RIP_DISC_PATH = '/rip';

export function todoHref(params: { kind?: string | null; mediaType?: string | null; mediaId?: string | null } = {}): string {
  const search = new URLSearchParams();
  if (params.kind) search.set('kind', params.kind);
  if (params.mediaType && params.mediaId) {
    search.set('mediaType', params.mediaType);
    search.set('mediaId', params.mediaId);
  }
  const qs = search.toString();
  return `${TODO_PATH}${qs ? `?${qs}` : ''}`;
}

export type TitleTab = 'files' | 'discs' | 'episodes';

/** The tab an item's title link opens: Episodes for missing episodes, else Files. */
export const itemTitleTab = (item: Pick<AttentionItem, 'kind'>): TitleTab => (item.kind === 'missing_episodes' ? 'episodes' : 'files');

/** The title detail page of the item's title, on the given tab; null without a title. */
export function titleHref(item: Pick<AttentionItem, 'mediaType' | 'catalogType' | 'mediaId'>, tab: TitleTab = 'files'): string | null {
  const type = item.mediaType || item.catalogType;
  if (!type || !item.mediaId) return null;
  return `/titles/${encodeURIComponent(type)}/${encodeURIComponent(item.mediaId)}?tab=${tab}`;
}

export function discHref(discId: string): string {
  return `/discs/discs/${encodeURIComponent(discId)}`;
}

// ---------------------------------------------------------------------------
// Actions
// ---------------------------------------------------------------------------

export type AttentionAction =
  | { type: 'assign-queue'; label: string; queueItemId: string; queueStatus: string | null }
  | { type: 'reassign-file'; label: string; filePath: string; fileName: string }
  | { type: 'rename'; label: string; fileId: string }
  | { type: 'clear-flag'; label: string; fileId: string }
  | { type: 'rescan'; label: string }
  | { type: 'fix-finding'; label: string; findingId: string }
  | { type: 'remove-record'; label: string; fileId: string }
  | { type: 'link-disc'; label: string; discId: string; discTitle: string; mediaType: string; mediaId: string }
  | { type: 'link'; label: string; href: string };

export interface ItemActions {
  primary: AttentionAction | null;
  secondary: AttentionAction[];
  /** Shown under the row when there is no automatic fix. */
  note?: string;
}

const baseName = (path: string | null | undefined): string => (path ?? '').split(/[\\/]/).filter(Boolean).pop() ?? '';

/** The MediaFile the file dialogs need, from the item's FileDTO or its path. */
export function itemFile(item: AttentionItem): MediaFile | null {
  if (item.subjectType !== 'media_file') return null;
  if (item.file) return item.file;
  const filePath = item.filePath ?? '';
  return {
    id: item.subjectId,
    fileName: baseName(filePath) || item.title,
    filePath,
    fileSize: null,
    detectedMediaType: null,
    assignmentStatus: null,
    targetPath: null,
    organizationStatus: null,
    createdAt: item.createdAt,
    relativePath: item.relativePath,
  };
}

export const isHandFlagged = (item: AttentionItem): boolean =>
  item.kind === 'needs_review' && (item.reasons.includes('flagged') || !item.dismissible);

const openTitle = (item: AttentionItem, label = 'Open title', tab: TitleTab = 'files'): AttentionAction | null => {
  const href = titleHref(item, tab);
  return href ? { type: 'link', label, href } : null;
};

const compact = (actions: Array<AttentionAction | null>): AttentionAction[] => actions.filter((a): a is AttentionAction => a !== null);

/** A name-check finding with a rename or move the app can carry out (the backend says so in `reasons`). */
export const hasFindingFix = (item: AttentionItem): boolean => item.subjectType === 'finding' && item.reasons.includes('has_fix');

const fixFinding = (item: AttentionItem): AttentionAction => ({ type: 'fix-finding', label: 'Fix…', findingId: item.subjectId });

/**
 * The discs of a possible-duplicate disc item: `discIds`, else the ids in the subject
 * ("<id>+<id>", for a server that sends no `discIds`).
 */
export function duplicateDiscIds(item: Pick<AttentionItem, 'subjectType' | 'subjectId' | 'discIds'>): string[] {
  if (item.subjectType !== 'disc') return [];
  if (item.discIds && item.discIds.length > 0) return item.discIds;
  return item.subjectId.split('+').filter(Boolean);
}

/** The action that fixes an item, plus the other useful links. */
export function itemActions(item: AttentionItem): ItemActions {
  switch (item.kind) {
    case 'needs_assignment': {
      if (item.subjectType === 'queue_item' && (item.queueItemId || item.subjectId)) {
        return {
          primary: { type: 'assign-queue', label: 'Assign…', queueItemId: item.queueItemId || item.subjectId, queueStatus: item.queue?.status ?? null },
          secondary: [{ type: 'link', label: 'Open in the Inbox', href: INBOX_PATH }],
        };
      }
      if (item.subjectType === 'media_file' && item.filePath) {
        return {
          primary: { type: 'reassign-file', label: 'Assign…', filePath: item.filePath, fileName: itemFile(item)?.fileName ?? item.title },
          secondary: compact([openTitle(item)]),
        };
      }
      return { primary: { type: 'link', label: 'Open the Inbox', href: INBOX_PATH }, secondary: [] };
    }
    case 'needs_rename': {
      if (item.subjectType === 'media_file') {
        return { primary: { type: 'rename', label: 'Rename…', fileId: item.subjectId }, secondary: compact([openTitle(item)]) };
      }
      return {
        primary: openTitle(item, 'Open title files'),
        secondary: [],
        note: 'Only the title folder name differs. There is no automatic fix yet; rename the folder on disk, then check the library again.',
      };
    }
    case 'needs_review': {
      const open = openTitle(item, 'Open title files');
      if (hasFindingFix(item)) return { primary: fixFinding(item), secondary: compact([open]) };
      if (isHandFlagged(item) && item.subjectType === 'media_file') {
        return { primary: { type: 'clear-flag', label: 'Clear flag', fileId: item.subjectId }, secondary: compact([open]) };
      }
      if (item.reasons.includes('extra_unconfirmed')) {
        return { primary: { type: 'link', label: 'Confirm in the Inbox', href: INBOX_EXTRAS_PATH }, secondary: compact([open]) };
      }
      return { primary: open, secondary: [] };
    }
    case 'possible_duplicate': {
      if (item.subjectType === 'disc') {
        const discIds = duplicateDiscIds(item);
        const discLinks: AttentionAction[] = discIds.map((id, index) => ({ type: 'link', label: `Open disc ${index + 1}`, href: discHref(id) }));
        return {
          primary: discLinks[0] ?? openTitle(item, 'Open title', 'discs'),
          secondary: compact([...discLinks.slice(1), openTitle(item, 'Open title', 'discs')]),
        };
      }
      const open = openTitle(item, 'Open title files');
      if (hasFindingFix(item)) return { primary: fixFinding(item), secondary: compact([open]) };
      return { primary: open, secondary: [] };
    }
    case 'missing_file': {
      const secondary: AttentionAction[] = [{ type: 'rescan', label: 'Check library' }];
      if (item.subjectType === 'media_file') secondary.push({ type: 'remove-record', label: 'Remove record…', fileId: item.subjectId });
      return { primary: openTitle(item, 'Open title files'), secondary };
    }
    case 'no_disc_link': {
      const type = item.mediaType || item.catalogType;
      const discs = openTitle(item, 'Open Discs & Tapes', 'discs');
      if (item.discId && type && item.mediaId) {
        return {
          primary: { type: 'link-disc', label: 'Link files…', discId: item.discId, discTitle: item.expected || 'Disc', mediaType: type, mediaId: item.mediaId },
          secondary: compact([discs]),
        };
      }
      return { primary: discs, secondary: [] };
    }
    case 'name_check': {
      const open = openTitle(item, 'Open title files');
      if (hasFindingFix(item)) return { primary: fixFinding(item), secondary: compact([open]) };
      return { primary: open, secondary: [] };
    }
    case 'unprobed':
      return { primary: openTitle(item, 'Open title files'), secondary: [{ type: 'rescan', label: 'Check library' }] };
    case 'missing_episodes':
      return { primary: openTitle(item, 'Open episodes', 'episodes'), secondary: [] };
    case 'upgrade_candidate': {
      const disc = item.discId ? { type: 'link' as const, label: 'Open disc', href: discHref(item.discId) } : null;
      return {
        primary: disc ?? openTitle(item, 'Open title', 'discs'),
        secondary: compact([openTitle(item, 'Open title files'), { type: 'link', label: 'Rip a disc', href: RIP_DISC_PATH }]),
      };
    }
    case 'unripped_disc': {
      const discId = item.discId || item.subjectId;
      return {
        primary: { type: 'link', label: 'Open disc', href: discHref(discId) },
        secondary: [{ type: 'link', label: 'Rip a disc', href: RIP_DISC_PATH }],
      };
    }
    default:
      return { primary: openTitle(item), secondary: [] };
  }
}

/**
 * Seasons a missing-episodes item can be dismissed one by one ("Not collecting season 2").
 * Empty with a single season: dismissing the item already means that season.
 */
export function dismissibleSeasons(item: AttentionItem): number[] {
  if (item.kind !== 'missing_episodes' || !item.dismissible) return [];
  const seasons = (item.seasons ?? []).map((season) => season.seasonNumber);
  return seasons.length > 1 ? seasons : [];
}

/** Files that can go through the rename dialog (bulk "Rename selected"). */
export const isRenamableFile = (item: AttentionItem): boolean => item.kind === 'needs_rename' && item.subjectType === 'media_file';

// ---------------------------------------------------------------------------
// Filtering and grouping
// ---------------------------------------------------------------------------

/** Case-insensitive match on the item title, its title's name and the file name / paths. */
export function filterItems(items: AttentionItem[], query: string): AttentionItem[] {
  const needle = query.trim().toLowerCase();
  if (!needle) return items;
  return items.filter((item) =>
    [item.title, item.mediaTitle, item.file?.fileName, item.filePath, item.relativePath, item.current, item.expected]
      .some((value) => (value ?? '').toLowerCase().includes(needle)),
  );
}

export interface AttentionTitleGroup {
  key: string;
  mediaType: string | null;
  mediaId: string | null;
  mediaTitle: string;
  items: AttentionItem[];
}

export const NO_TITLE_GROUP = 'No title yet';

/** Items grouped by the title they belong to, in first-appearance order; items without a title go last. */
export function groupByTitle(items: AttentionItem[]): AttentionTitleGroup[] {
  const groups = new Map<string, AttentionTitleGroup>();
  let untitled: AttentionTitleGroup | null = null;
  for (const item of items) {
    if (!item.mediaId) {
      untitled ??= { key: 'none', mediaType: null, mediaId: null, mediaTitle: NO_TITLE_GROUP, items: [] };
      untitled.items.push(item);
      continue;
    }
    const key = `${item.catalogType ?? item.mediaType}:${item.mediaId}`;
    let group = groups.get(key);
    if (!group) {
      group = { key, mediaType: item.mediaType || item.catalogType, mediaId: item.mediaId, mediaTitle: item.mediaTitle || 'Untitled', items: [] };
      groups.set(key, group);
    }
    group.items.push(item);
  }
  return [...groups.values(), ...(untitled ? [untitled] : [])];
}

// ---------------------------------------------------------------------------
// Summary phrases (title banner)
// ---------------------------------------------------------------------------

const s = (n: number) => (n === 1 ? '' : 's');

function phrase(kind: AttentionKind, items: AttentionItem[]): string {
  const n = items.length;
  const files = items.every((item) => item.subjectType === 'media_file');
  switch (kind) {
    case 'needs_assignment':
      return `${n} file${s(n)} need${n === 1 ? 's' : ''} assignment`;
    case 'needs_rename':
      if (!files && n === 1 && items[0].subjectType === 'title') return 'the folder needs renaming';
      return `${n} ${files ? 'file' : 'item'}${s(n)} need${n === 1 ? 's' : ''} renaming`;
    case 'needs_review':
      return items.every(isHandFlagged) ? `${n} flagged for a second look` : `${n} need${n === 1 ? 's' : ''} a second look`;
    case 'possible_duplicate':
      return `${n} possible duplicate${s(n)}`;
    case 'missing_file':
      return `${n} file${s(n)} missing`;
    case 'no_disc_link':
      return 'no files linked to its disc';
    case 'missing_episodes': {
      const missing = items.reduce((sum, item) => sum + (item.seasons ?? []).reduce((acc, season) => acc + season.missing, 0), 0);
      return missing > 0 ? `${missing} episode${s(missing)} missing` : 'episodes missing';
    }
    case 'upgrade_candidate':
      return 'a better disc is not ripped yet';
    case 'name_check':
      return `${n} found by the name check`;
    case 'unprobed':
      return `${n} file${s(n)} without technical details`;
    case 'unripped_disc':
      return `${n} disc${s(n)} not ripped`;
    default:
      return `${n} item${s(n)}`;
  }
}

/** "2 files need renaming · 1 flagged for a second look", in kind order. Empty for no items. */
export function summarizeItems(items: AttentionItem[]): string {
  const parts = ATTENTION_KINDS
    .map((meta) => ({ kind: meta.kind, items: items.filter((item) => item.kind === meta.kind) }))
    .filter((entry) => entry.items.length > 0)
    .map((entry) => phrase(entry.kind, entry.items));
  if (parts.length === 0) return '';
  const text = parts.join(' · ');
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** "6 items need attention" (badge label). */
export const attentionCountLabel = (total: number): string => `${total} item${s(total)} need${total === 1 ? 's' : ''} attention`;
