import type { SvgIconComponent } from '@mui/icons-material';
import {
  AlbumOutlined,
  ChecklistOutlined,
  HistoryOutlined,
  HomeOutlined,
  InboxOutlined,
  Inventory2Outlined,
  LibraryBooksOutlined,
  MenuBookOutlined,
  MovieFilterOutlined,
  SettingsOutlined,
  VideocamOutlined,
  BookmarkBorderOutlined,
} from '@mui/icons-material';

/**
 * The sidebar: Home, then three groups named after what you do there (bring
 * files in, look at the collection, fix it up), then Settings. `purpose` is
 * the one line shown under the page title (see PAGE_PURPOSE).
 */

export interface NavItem {
  id: string;
  label: string;
  href: string;
  icon: SvgIconComponent;
  /** Required `?view=` value for this item to be active. */
  view?: string;
  /** Other path prefixes that should highlight this item (pages without their own entry). */
  alsoMatch?: string[];
}

export interface NavGroup {
  id: string;
  /** Omitted for the ungrouped entries (Home, Settings). */
  label?: string;
  items: NavItem[];
}

/** One sentence per page, shown under its title. */
export const PAGE_PURPOSE = {
  home: 'What needs you today, and what the app did on its own.',
  inbox: 'New files that need a decision before they are filed.',
  rip: 'Copy a DVD or Blu-ray into the library.',
  tape: 'Digitize a VHS or Mini DV tape.',
  titles: 'Every movie and show, and the files you have for each.',
  discs: 'What you own physically and where it is stored.',
  shelves: 'Your boxes and binders, and what is in each one.',
  wishlist: 'Titles you want but do not own yet.',
  stats: 'Your collection in numbers: what you own, where it is stored and what is lent out.',
  todo: 'Problems in the library, one list, each with a fix button.',
  activity: 'Everything the app moved, renamed or deleted, with undo.',
  settings: 'Folders, automation, connections, notifications, passphrase.',
  glossary: 'The words the app uses, in plain language.',
} as const;

/** Links in the sidebar footer, under the main groups. Not part of the workflow groups. */
export const FOOTER_ITEMS: NavItem[] = [
  { id: 'glossary', label: 'Glossary', href: '/glossary', icon: MenuBookOutlined },
];

export const NAV_GROUPS: NavGroup[] = [
  {
    id: 'home',
    // Stats has no entry of its own: Home links to it.
    items: [{ id: 'home', label: 'Home', href: '/dashboard', icon: HomeOutlined, alsoMatch: ['/stats'] }],
  },
  {
    id: 'bring-in',
    label: 'Bring in',
    items: [
      { id: 'inbox', label: 'Inbox', href: '/inbox', icon: InboxOutlined },
      { id: 'rip-disc', label: 'Rip a disc', href: '/rip', icon: AlbumOutlined },
      { id: 'tape-capture', label: 'Capture a tape', href: '/tape', icon: VideocamOutlined },
    ],
  },
  {
    id: 'collection',
    label: 'Collection',
    items: [
      { id: 'titles', label: 'Titles', href: '/titles', icon: MovieFilterOutlined },
      { id: 'physical-media', label: 'Discs & Tapes', href: '/discs', icon: LibraryBooksOutlined },
      { id: 'shelves', label: 'Shelves', href: '/shelves', icon: Inventory2Outlined },
      { id: 'wishlist', label: 'Wishlist', href: '/wishlist', icon: BookmarkBorderOutlined },
    ],
  },
  {
    id: 'fix-up',
    label: 'Fix up',
    items: [
      { id: 'todo', label: 'To-Do', href: '/todo', icon: ChecklistOutlined },
      { id: 'activity', label: 'Activity', href: '/activity', icon: HistoryOutlined },
    ],
  },
  {
    id: 'settings',
    items: [{ id: 'settings', label: 'Settings', href: '/settings', icon: SettingsOutlined }],
  },
];

/** The sidebar groups, without any that are empty, and without the items in `hidden`. */
export function getNavGroups(groups: NavGroup[] = NAV_GROUPS, hidden: readonly string[] = []): NavGroup[] {
  return groups
    .map((group) => (hidden.length ? { ...group, items: group.items.filter((item) => !hidden.includes(item.id)) } : group))
    .filter((group) => group.items.length > 0);
}

function pathOf(href: string): string {
  return href.split('?')[0];
}

function pathMatches(pathname: string, prefix: string): boolean {
  return pathname === prefix || pathname.startsWith(`${prefix}/`);
}

/**
 * The id of the item to highlight: the longest matching path wins, a `view`
 * item only matches its own `?view=`, and a view-less item steps aside when a
 * sibling on the same path claims the current view.
 */
export function findActiveNavItem(groups: NavGroup[], pathname: string | null, view: string | null): string | null {
  if (!pathname) return null;
  const items = groups.flatMap((group) => group.items);
  let best: { id: string; score: number } | null = null;

  for (const item of items) {
    const ownPath = pathOf(item.href);
    if (item.view !== undefined && item.view !== view) continue;
    if (item.view === undefined && view) {
      const claimed = items.some((other) => other !== item && other.view === view && pathOf(other.href) === ownPath);
      if (claimed && pathname === ownPath) continue;
    }
    for (const prefix of [ownPath, ...(item.alsoMatch ?? [])]) {
      if (!pathMatches(pathname, prefix)) continue;
      const score = prefix.length + (item.view !== undefined ? 1000 : 0);
      if (!best || score > best.score) best = { id: item.id, score };
    }
  }
  return best?.id ?? null;
}

/** Title for the top bar: the active item's label, or a fallback. */
export function findNavLabel(groups: NavGroup[], id: string | null): string | null {
  if (!id) return null;
  return groups.flatMap((group) => group.items).find((item) => item.id === id)?.label ?? null;
}

/** Routes that render full-screen, without the sidebar and top bar. */
const SHELL_FREE_PATHS = new Set(['/', '/login']);

export function isShellHidden(pathname: string | null): boolean {
  return pathname !== null && SHELL_FREE_PATHS.has(pathname);
}
