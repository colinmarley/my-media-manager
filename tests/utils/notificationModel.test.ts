import { describe, expect, it } from 'vitest';
import {
  ANNOUNCED_KEEP_MS,
  ANNOUNCED_MAX,
  DEFAULT_PREFS,
  EMPTY_INBOX_WATCH,
  INBOX_BATCH_MAX_MS,
  detectJobNotices,
  detectRipNotices,
  HIDDEN_POLL_MS,
  NOTIFICATION_POLL_MS,
  needsServerPoll,
  pollDue,
  parseAnnounced,
  parsePrefs,
  rememberAnnounced,
  stepInbox,
  unannounced,
  type AppNotice,
  type InboxWatch,
} from '@/service/notifications/notificationModel';
import type { RipJob } from '@/types/disc-ripper/DiscRipper.type';
import type { BackgroundJob } from '@/service/system/SystemStatusService';

const job = (id: string, status: RipJob['status'], extra: Partial<RipJob> = {}): RipJob => ({
  id,
  created_at: '2026-11-30T10:00:00Z',
  updated_at: '2026-11-30T10:00:00Z',
  disc_type: 'bluray',
  media_type: 'movie',
  title: 'Alien',
  year: 1979,
  imdb_id: null,
  season: null,
  mkv_title_indices: [0],
  episode_map: null,
  status,
  progress: 0,
  error: null,
  rip_dir: null,
  output_paths: [],
  catalog_disc_id: null,
  title_content_types: null,
  ...extra,
});

const bgJob = (id: string, extra: Partial<BackgroundJob> = {}): BackgroundJob => ({
  id,
  label: 'Library check',
  description: '',
  enabled: true,
  note: null,
  running: false,
  lastStartedAt: null,
  lastFinishedAt: null,
  result: 'ok',
  summary: null,
  lastError: null,
  lastErrorAt: null,
  ...extra,
});

describe('parsePrefs', () => {
  it('is off with every kind on by default, and for junk', () => {
    expect(parsePrefs(null)).toEqual(DEFAULT_PREFS);
    expect(parsePrefs('not json')).toEqual(DEFAULT_PREFS);
    expect(parsePrefs('null')).toEqual(DEFAULT_PREFS);
  });

  it('reads saved switches and fills in missing kinds', () => {
    expect(parsePrefs(JSON.stringify({ enabled: true, kinds: { inbox: false } }))).toEqual({
      enabled: true,
      kinds: { rips: true, inbox: false, jobs: true },
    });
    expect(parsePrefs(JSON.stringify({ enabled: 'yes' })).enabled).toBe(false);
  });

  it('polls the server only while the Inbox or job notices are on', () => {
    expect(needsServerPoll(DEFAULT_PREFS)).toBe(false);
    expect(needsServerPoll({ enabled: true, kinds: { rips: true, inbox: false, jobs: false } })).toBe(false);
    expect(needsServerPoll({ enabled: true, kinds: { rips: false, inbox: false, jobs: true } })).toBe(true);
  });
});

describe('detectRipNotices', () => {
  it('takes the first answer as a baseline, even with finished and failed jobs in it', () => {
    const { notices, next } = detectRipNotices(null, [job('a', 'done'), job('b', 'failed'), job('c', 'ripping')]);
    expect(notices).toEqual([]);
    expect(next).toEqual({ a: 'done', b: 'failed', c: 'ripping' });
  });

  it('announces a running job that is next seen done or failed', () => {
    const baseline = { a: 'ripping', b: 'delivering', c: 'queued' };
    const { notices } = detectRipNotices(baseline, [
      job('a', 'done', { updated_at: '2026-11-30T11:00:00Z' }),
      job('b', 'failed', { title: 'Firefly', media_type: 'show', season: 1, year: 0, error: 'Drive read error' }),
      job('c', 'ripping'),
    ]);
    expect(notices.map((n) => [n.kind, n.title, n.href])).toEqual([
      ['rips', 'Rip finished', '/rip'],
      ['rips', 'Rip failed', '/rip'],
    ]);
    expect(notices[0].body).toBe('Alien (1979) is ripped. Its files go to the Inbox to be filed.');
    expect(notices[0].key).toBe('rip:a:done:2026-11-30T11:00:00Z');
    expect(notices[1].body).toBe('Firefly, season 1: Drive read error');
  });

  it('does not announce jobs first seen finished, cancelled jobs, or jobs already finished', () => {
    const { notices } = detectRipNotices(
      { a: 'done', b: 'ripping' },
      [job('a', 'done'), job('b', 'cancelled'), job('new', 'done')],
    );
    expect(notices).toEqual([]);
  });

  it('keeps the last good baseline while the ripper does not answer', () => {
    const baseline = { a: 'ripping' };
    const missed = detectRipNotices(baseline, null);
    expect(missed).toEqual({ notices: [], next: baseline });
    expect(detectRipNotices(missed.next, [job('a', 'done')]).notices).toHaveLength(1);
  });

  it('tells a retried job\'s second failure from its first', () => {
    const first = detectRipNotices({ a: 'ripping' }, [job('a', 'failed', { updated_at: 't1' })]).notices[0];
    const second = detectRipNotices({ a: 'queued' }, [job('a', 'failed', { updated_at: 't2' })]).notices[0];
    expect(first.key).not.toBe(second.key);
  });

  it('keeps long errors short', () => {
    const { notices } = detectRipNotices({ a: 'ripping' }, [job('a', 'failed', { error: 'x'.repeat(400) })]);
    expect(notices[0].body.length).toBeLessThanOrEqual(160);
  });
});

describe('stepInbox', () => {
  const run = (counts: number[], gapMs = 30_000) => {
    let state: InboxWatch = EMPTY_INBOX_WATCH;
    const notices: AppNotice[] = [];
    counts.forEach((count, i) => {
      const { notice, next } = stepInbox(state, count, i * gapMs);
      state = next;
      if (notice) notices.push(notice);
    });
    return notices;
  };

  it('never announces what was waiting when the app was opened', () => {
    expect(run([40, 40, 40])).toEqual([]);
  });

  it('sends one notice for a batch that arrives over several polls, once it stops rising', () => {
    const notices = run([3, 5, 9, 12, 12]);
    expect(notices).toHaveLength(1);
    expect(notices[0]).toMatchObject({ kind: 'inbox', title: 'New files in the Inbox', body: '9 new files need review.', href: '/inbox' });
  });

  it('says "1 new file" for one', () => {
    expect(run([0, 1, 1])[0].body).toBe('1 new file needs review.');
  });

  it('counts the peak even when some were reviewed before the batch closed', () => {
    expect(run([2, 6, 4])[0].body).toBe('4 new files need review.');
  });

  it('announces separate batches separately, with different keys', () => {
    const notices = run([0, 2, 2, 2, 5, 5]);
    expect(notices.map((n) => n.body)).toEqual(['2 new files need review.', '3 new files need review.']);
    expect(notices[0].key).not.toBe(notices[1].key);
  });

  it('does not announce files leaving the Inbox', () => {
    expect(run([10, 6, 2, 2])).toEqual([]);
  });

  it('announces steady arrivals at least every few minutes instead of waiting for them to stop', () => {
    const steps = Math.ceil(INBOX_BATCH_MAX_MS / 30_000) + 2;
    const counts = Array.from({ length: steps }, (_, i) => i);
    const notices = run(counts);
    expect(notices.length).toBe(1);
  });
});

describe('detectJobNotices', () => {
  const failed = (when: string, error = 'share not mounted') =>
    bgJob('inventory', { result: 'failed', lastError: error, lastErrorAt: when, lastFinishedAt: when });

  it('takes the first read as a baseline', () => {
    const { notices, next } = detectJobNotices(null, [failed('t1'), bgJob('retention')]);
    expect(notices).toEqual([]);
    expect(next).toEqual(['job:inventory:t1']);
  });

  it('announces a new failure once', () => {
    const first = detectJobNotices([], [failed('t2')]);
    expect(first.notices).toHaveLength(1);
    expect(first.notices[0]).toMatchObject({
      kind: 'jobs',
      title: 'Background job failed',
      body: 'Library check: share not mounted',
      href: '/settings?tab=status',
    });
    expect(detectJobNotices(first.next, [failed('t2')]).notices).toEqual([]);
    expect(detectJobNotices(first.next, [failed('t3')]).notices).toHaveLength(1);
  });

  it('ignores jobs that did not fail and keeps the baseline when the list cannot be read', () => {
    expect(detectJobNotices([], [bgJob('a', { result: 'stopped' }), bgJob('b', { running: true, result: null })]).notices).toEqual([]);
    expect(detectJobNotices(['x'], null)).toEqual({ notices: [], next: ['x'] });
  });
});

describe('announced log', () => {
  const notice = (key: string): AppNotice => ({ key, kind: 'rips', title: '', body: '', href: '/' });

  it('drops events announced before, in this or another tab, and repeats in one batch', () => {
    const log = { 'rip:a:done:t': 1 };
    expect(unannounced([notice('rip:a:done:t'), notice('rip:b:done:t'), notice('rip:b:done:t')], log).map((n) => n.key))
      .toEqual(['rip:b:done:t']);
  });

  it('remembers new keys, forgets old ones and stays small', () => {
    const now = ANNOUNCED_KEEP_MS * 2;
    const log = rememberAnnounced({ old: 1, recent: now - 1000 }, ['new'], now);
    expect(Object.keys(log).sort()).toEqual(['new', 'recent']);

    const many = Object.fromEntries(Array.from({ length: ANNOUNCED_MAX + 50 }, (_, i) => [`k${i}`, now - i]));
    const capped = rememberAnnounced(many, [], now);
    expect(Object.keys(capped)).toHaveLength(ANNOUNCED_MAX);
    expect(capped.k0).toBe(now);
  });

  it('reads a stored log and ignores junk', () => {
    expect(parseAnnounced(JSON.stringify({ a: 5, b: 'x' }))).toEqual({ a: 5 });
    expect(parseAnnounced('[1]')).toEqual({});
    expect(parseAnnounced('{')).toEqual({});
    expect(parseAnnounced(null)).toEqual({});
  });
});

describe('pollDue', () => {
  it('checks on every tick while the tab is visible', () => {
    expect(pollDue(false, null, 0)).toBe(true);
    expect(pollDue(false, 0, NOTIFICATION_POLL_MS)).toBe(true);
  });

  it('checks about once a minute while hidden, starting at once', () => {
    expect(pollDue(true, null, 5)).toBe(true);
    expect(pollDue(true, 0, NOTIFICATION_POLL_MS)).toBe(false);
    expect(pollDue(true, 0, HIDDEN_POLL_MS)).toBe(true);
    // A background timer firing slightly early still counts.
    expect(pollDue(true, 0, HIDDEN_POLL_MS - 1_000)).toBe(true);
  });
});
