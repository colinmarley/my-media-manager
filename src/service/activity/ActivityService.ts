/**
 * The Activity page (/api/activity): what the app did to files, newest first, and undo.
 * The helpers below the calls are pure, so the page's wording is tested without rendering it.
 */
import { api, ApiError } from '../api/apiClient';

export type ActivityKind = 'filed' | 'renamed' | 'fixed' | 'ignored' | 'dismissed';
export type ActivityFilter = 'all' | 'filed' | 'renamed' | 'ignored';
export type ActivityState = 'done' | 'undone' | 'failed';

export interface ActivityFileMove {
  from: string | null;
  to: string | null;
}

export interface ActivityEntry {
  /** `item:<id>`, `batch:<id>`, `op:<id>` or `queue:<id>`; sent back to undo it. */
  id: string;
  kind: ActivityKind;
  at: string | null;
  name: string;
  from: string | null;
  to: string | null;
  fileCount: number;
  files: ActivityFileMove[];
  state: ActivityState;
  undoneAt: string | null;
  error: string | null;
  canUndo: boolean;
  blockedReason: string | null;
}

export interface ActivityPage {
  items: ActivityEntry[];
  total: number;
  counts: Record<ActivityFilter, number>;
}

export interface ActivityUndoResult {
  success: boolean;
  message: string;
}

export const ACTIVITY_FILTERS: { key: ActivityFilter; label: string }[] = [
  { key: 'all', label: 'All' },
  { key: 'filed', label: 'Filed' },
  { key: 'renamed', label: 'Renamed' },
  { key: 'ignored', label: 'Ignored' },
];

export const ACTIVITY_PAGE_SIZE = 50;

const EMPTY_COUNTS: Record<ActivityFilter, number> = { all: 0, filed: 0, renamed: 0, ignored: 0 };

export async function getActivity(kind: ActivityFilter, offset = 0, limit = ACTIVITY_PAGE_SIZE): Promise<ActivityPage> {
  const query = new URLSearchParams({ kind, limit: String(limit), offset: String(offset) });
  const response = await api.get<Partial<ActivityPage> | null>(`/api/activity?${query.toString()}`);
  return {
    items: Array.isArray(response?.items) ? response!.items : [],
    total: Number(response?.total ?? 0) || 0,
    counts: { ...EMPTY_COUNTS, ...(response?.counts ?? {}) },
  };
}

export async function undoActivity(entry: ActivityEntry): Promise<ActivityUndoResult> {
  const response = await api.post<{ success?: boolean; data?: { message?: string } }>('/api/activity/undo', { id: entry.id });
  return { success: response?.success !== false, message: response?.data?.message ?? 'Undone.' };
}

const KIND_LABELS: Record<ActivityKind, string> = {
  filed: 'Filed',
  renamed: 'Renamed',
  fixed: 'Compliance fix',
  ignored: 'Ignored',
  dismissed: 'Dismissed',
};

export const activityKindLabel = (kind: ActivityKind): string => KIND_LABELS[kind] ?? kind;

const plural = (count: number) => `${count} file${count === 1 ? '' : 's'}`;

/** The button on a row: moves are undone, a closed Inbox row is put back. */
export const undoLabel = (entry: ActivityEntry): string =>
  entry.kind === 'ignored' || entry.kind === 'dismissed' ? 'Put back' : 'Undo';

/** The question asked before an undo, in terms of what happens to the files. */
export function undoConfirmCopy(entry: ActivityEntry): { title: string; description: string; confirmLabel: string } {
  if (entry.kind === 'ignored' || entry.kind === 'dismissed') {
    return {
      title: `Put ${entry.name} back in the Inbox?`,
      description: 'The file has not moved. It returns to Queue & Review and is matched again.',
      confirmLabel: 'Put back',
    };
  }
  if (entry.kind === 'filed') {
    return {
      title: `Undo filing ${entry.name}?`,
      description:
        `${entry.fileCount === 1 ? 'The file moves' : `${plural(entry.fileCount)} move`} out of the library, back to the ingest folder, `
        + 'and the item returns to Queue & Review. Nothing is moved if a file has changed since.',
      confirmLabel: `Move ${plural(entry.fileCount)} back`,
    };
  }
  return {
    title: `Undo the ${entry.kind === 'fixed' ? 'fix' : 'rename'} of ${entry.name}?`,
    description:
      `${entry.fileCount === 1 ? 'The file gets' : `${plural(entry.fileCount)} get`} the old name and place back. `
      + 'Nothing is moved if a file has changed since.',
    confirmLabel: `Move ${plural(entry.fileCount)} back`,
  };
}

/** What to tell the user when an undo is refused: the server's message and its reasons. */
export function undoErrorText(error: unknown): string {
  if (error instanceof ApiError) {
    try {
      const detail = JSON.parse(error.body)?.detail;
      if (detail && typeof detail.message === 'string') {
        const problems: string[] = Array.isArray(detail.problems) ? detail.problems.filter(Boolean) : [];
        return problems.length > 0 ? `${detail.message}. ${problems.join('; ')}` : detail.message;
      }
    } catch {
      // not JSON: fall through to the plain message
    }
  }
  return error instanceof Error ? error.message : 'Undo failed.';
}

/** The folder part of a path, for the "from" and "to" lines. */
export function folderOf(path: string | null): string {
  if (!path) return '';
  const cut = Math.max(path.lastIndexOf('/'), path.lastIndexOf('\\'));
  return cut > 0 ? path.slice(0, cut) : path;
}

const ActivityService = { getActivity, undoActivity };

export default ActivityService;
