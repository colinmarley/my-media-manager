/**
 * Browser notifications: what counts as new, how Inbox arrivals are batched, and what has already
 * been announced. Pure (no timers, no storage, no Notification API), so every rule is unit-tested
 * in tests/utils/notificationModel.test.ts. The shell's NotificationWatcher feeds it the data the
 * app already polls and shows what comes out.
 *
 * Rules:
 *   - The first answer from each source is only a baseline: whatever was already true when the
 *     app was opened (or notifications were switched on) is never announced.
 *   - A rip is announced when a job that was queued, ripping or delivering is next seen done or
 *     failed. A job first seen already finished is not announced.
 *   - New Inbox files are announced once per batch: the count of files waiting for review rising
 *     over one or more polls is one notification, sent when it stops rising (or after
 *     INBOX_BATCH_MAX_MS of steady arrivals).
 *   - A background job is announced when a failure appears that the baseline did not have
 *     (each failure is told apart by its time).
 *   - The watcher checks every 30 s while the tab is visible and about once a minute while it is
 *     hidden (pollDue), so events are announced in a background tab too.
 *   - Every announced event is remembered by key (kept in the browser), so a reload or a second
 *     tab does not announce it again.
 */
import type { RipJob } from '@/types/disc-ripper/DiscRipper.type';
import type { BackgroundJob } from '@/service/system/SystemStatusService';

export type NotificationKind = 'rips' | 'inbox' | 'jobs';

export const NOTIFICATION_KINDS: { kind: NotificationKind; label: string; description: string }[] = [
  { kind: 'rips', label: 'A rip finishes or fails', description: 'When the disc ripper is done with a disc, or stops with an error.' },
  { kind: 'inbox', label: 'New files need review', description: 'When new files wait in the Inbox for a decision. One notification for a batch of files.' },
  { kind: 'jobs', label: 'A background job fails', description: 'When one of the server\'s own jobs, such as the library check, stops with an error.' },
];

export interface NotificationPrefs {
  /** The main switch. Notifications also need the browser's permission. */
  enabled: boolean;
  kinds: Record<NotificationKind, boolean>;
}

export const DEFAULT_PREFS: NotificationPrefs = {
  enabled: false,
  kinds: { rips: true, inbox: true, jobs: true },
};

export const PREFS_STORAGE_KEY = 'mmm.notifications.prefs';
export const ANNOUNCED_STORAGE_KEY = 'mmm.notifications.announced';

/** Saved preferences, with anything missing or unreadable falling back to the defaults. */
export function parsePrefs(raw: string | null | undefined): NotificationPrefs {
  if (!raw) return { ...DEFAULT_PREFS, kinds: { ...DEFAULT_PREFS.kinds } };
  try {
    const value = JSON.parse(raw) as Partial<NotificationPrefs> | null;
    const kinds = (value && typeof value.kinds === 'object' && value.kinds) || {};
    return {
      enabled: value?.enabled === true,
      kinds: {
        rips: (kinds as Record<string, unknown>).rips !== false,
        inbox: (kinds as Record<string, unknown>).inbox !== false,
        jobs: (kinds as Record<string, unknown>).jobs !== false,
      },
    };
  } catch {
    return { ...DEFAULT_PREFS, kinds: { ...DEFAULT_PREFS.kinds } };
  }
}

/** One notification to show. `key` names the event; it doubles as the notification's tag. */
export interface AppNotice {
  key: string;
  kind: NotificationKind;
  title: string;
  body: string;
  /** The page a click opens. */
  href: string;
}

const MAX_BODY = 160;

function clip(text: string): string {
  const flat = text.replace(/\s+/g, ' ').trim();
  return flat.length > MAX_BODY ? `${flat.slice(0, MAX_BODY - 1)}…` : flat;
}

// ---------------------------------------------------------------------------
// rips
// ---------------------------------------------------------------------------

const ACTIVE_RIP = new Set(['queued', 'ripping', 'delivering']);

/** Last seen status of each job, by id. null until the ripper first answers. */
export type RipBaseline = Record<string, string> | null;

function ripName(job: RipJob): string {
  const title = job.title?.trim() || 'A disc';
  const season = job.media_type === 'show' && job.season ? `, season ${job.season}` : '';
  return job.year ? `${title} (${job.year})${season}` : `${title}${season}`;
}

export function detectRipNotices(previous: RipBaseline, jobs: RipJob[] | null): { notices: AppNotice[]; next: RipBaseline } {
  // An unreachable ripper changes nothing: the next answer is compared with the last good one.
  if (jobs === null) return { notices: [], next: previous };
  const next: Record<string, string> = {};
  for (const job of jobs) next[job.id] = job.status;
  if (previous === null) return { notices: [], next };

  const notices: AppNotice[] = [];
  for (const job of jobs) {
    const before = previous[job.id];
    if (!before || !ACTIVE_RIP.has(before)) continue;
    if (job.status === 'done') {
      notices.push({
        key: `rip:${job.id}:done:${job.updated_at}`,
        kind: 'rips',
        title: 'Rip finished',
        body: clip(`${ripName(job)} is ripped. Its files go to the Inbox to be filed.`),
        href: '/rip',
      });
    } else if (job.status === 'failed') {
      notices.push({
        key: `rip:${job.id}:failed:${job.updated_at}`,
        kind: 'rips',
        title: 'Rip failed',
        body: clip(`${ripName(job)}: ${job.error?.trim() || 'the ripper stopped with an error.'}`),
        href: '/rip',
      });
    }
  }
  return { notices, next };
}

// ---------------------------------------------------------------------------
// the Inbox
// ---------------------------------------------------------------------------

/** Steady arrivals are announced at least this often, instead of waiting for them to stop. */
export const INBOX_BATCH_MAX_MS = 3 * 60_000;

export interface InboxWatch {
  /** The count of files waiting for review at the last poll; null before the first. */
  last: number | null;
  /** The count just before the current batch started rising; null when no batch is open. */
  batchFrom: number | null;
  batchPeak: number;
  batchStartedAt: number | null;
}

export const EMPTY_INBOX_WATCH: InboxWatch = { last: null, batchFrom: null, batchPeak: 0, batchStartedAt: null };

function inboxNotice(count: number, startedAt: number): AppNotice {
  return {
    key: `inbox:${startedAt}`,
    kind: 'inbox',
    title: 'New files in the Inbox',
    body: count === 1 ? '1 new file needs review.' : `${count.toLocaleString()} new files need review.`,
    href: '/inbox',
  };
}

/** `waiting`: files in the Inbox waiting for a decision (queue status `needs_review`). */
export function stepInbox(state: InboxWatch, waiting: number, now: number): { notice: AppNotice | null; next: InboxWatch } {
  if (state.last === null) return { notice: null, next: { ...EMPTY_INBOX_WATCH, last: waiting } };

  if (waiting > state.last) {
    const batchFrom = state.batchFrom ?? state.last;
    const batchStartedAt = state.batchStartedAt ?? now;
    if (now - batchStartedAt >= INBOX_BATCH_MAX_MS) {
      // Files keep coming: announce what has arrived so far, and start counting again.
      return { notice: inboxNotice(waiting - batchFrom, batchStartedAt), next: { ...EMPTY_INBOX_WATCH, last: waiting } };
    }
    return { notice: null, next: { last: waiting, batchFrom, batchPeak: waiting, batchStartedAt } };
  }

  // No further rise: close the open batch, if any.
  if (state.batchFrom !== null && state.batchStartedAt !== null) {
    const added = state.batchPeak - state.batchFrom;
    return {
      notice: added > 0 ? inboxNotice(added, state.batchStartedAt) : null,
      next: { ...EMPTY_INBOX_WATCH, last: waiting },
    };
  }
  return { notice: null, next: { ...state, last: waiting } };
}

// ---------------------------------------------------------------------------
// background jobs
// ---------------------------------------------------------------------------

/** The failures already known, by key. null until the jobs are first read. */
export type JobBaseline = string[] | null;

function failureKey(job: BackgroundJob): string | null {
  if (job.result !== 'failed') return null;
  const when = job.lastErrorAt ?? job.lastFinishedAt;
  return when ? `job:${job.id}:${when}` : `job:${job.id}`;
}

export function detectJobNotices(previous: JobBaseline, jobs: BackgroundJob[] | null): { notices: AppNotice[]; next: JobBaseline } {
  if (jobs === null) return { notices: [], next: previous };
  const keys: string[] = [];
  const notices: AppNotice[] = [];
  const known = new Set(previous ?? []);
  for (const job of jobs) {
    const key = failureKey(job);
    if (!key) continue;
    keys.push(key);
    if (previous !== null && !known.has(key)) {
      notices.push({
        key,
        kind: 'jobs',
        title: 'Background job failed',
        body: clip(`${job.label}: ${job.lastError?.trim() || 'it stopped with an error.'}`),
        href: '/settings?tab=status',
      });
    }
  }
  return { notices, next: keys };
}

// ---------------------------------------------------------------------------
// what was announced
// ---------------------------------------------------------------------------

/** Announced event keys and when (ms since epoch). */
export type AnnouncedLog = Record<string, number>;

/** Old entries are dropped; the log never grows past this many. */
export const ANNOUNCED_KEEP_MS = 7 * 24 * 60 * 60_000;
export const ANNOUNCED_MAX = 300;

export function parseAnnounced(raw: string | null | undefined): AnnouncedLog {
  if (!raw) return {};
  try {
    const value = JSON.parse(raw);
    if (!value || typeof value !== 'object' || Array.isArray(value)) return {};
    const log: AnnouncedLog = {};
    for (const [key, at] of Object.entries(value)) if (typeof at === 'number') log[key] = at;
    return log;
  } catch {
    return {};
  }
}

/** The notices whose event has not been announced yet (in this browser, any tab). */
export function unannounced(notices: AppNotice[], log: AnnouncedLog): AppNotice[] {
  const seen = new Set<string>();
  return notices.filter((notice) => {
    if (log[notice.key] !== undefined || seen.has(notice.key)) return false;
    seen.add(notice.key);
    return true;
  });
}

export function rememberAnnounced(log: AnnouncedLog, keys: string[], now: number): AnnouncedLog {
  const merged: AnnouncedLog = { ...log };
  for (const key of keys) merged[key] = now;
  const kept = Object.entries(merged)
    .filter(([, at]) => now - at < ANNOUNCED_KEEP_MS)
    .sort((a, b) => b[1] - a[1])
    .slice(0, ANNOUNCED_MAX);
  return Object.fromEntries(kept);
}

/** Whether any source needs the shell's light queue/jobs poll. */
export function needsServerPoll(prefs: NotificationPrefs): boolean {
  return prefs.enabled && (prefs.kinds.inbox || prefs.kinds.jobs);
}

// ---------------------------------------------------------------------------
// how often the watcher checks
// ---------------------------------------------------------------------------

/** The watcher's tick, and its pace while the tab is visible. */
export const NOTIFICATION_POLL_MS = 30_000;
/** Its slower pace while the tab is in the background. */
export const HIDDEN_POLL_MS = 60_000;
/** Timers in a background tab fire a little late or early; a tick this close counts. */
const TICK_SLACK_MS = 2_000;

/** Whether a check is due now: every tick while visible, about once a minute while hidden. */
export function pollDue(hidden: boolean, lastRunAt: number | null, now: number): boolean {
  if (!hidden || lastRunAt === null) return true;
  return now - lastRunAt >= HIDDEN_POLL_MS - TICK_SLACK_MS;
}
