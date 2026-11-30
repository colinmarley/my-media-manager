import React from 'react';
import { act, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const push = vi.fn();
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push, replace: vi.fn(), refresh: vi.fn() }),
}));

const ingress = vi.hoisted(() => ({ getQueueStatus: vi.fn() }));
vi.mock('@/service/ingress/IngressAutomationService', () => ({ default: ingress }));

const system = vi.hoisted(() => ({ getBackgroundJobs: vi.fn() }));
vi.mock('@/service/system/SystemStatusService', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/system/SystemStatusService')>();
  return { ...actual, getBackgroundJobs: system.getBackgroundJobs };
});

const ripper = vi.hoisted(() => ({ listJobs: vi.fn() }));
vi.mock('@/service/disc-ripper/DiscRipperService', () => ({ DiscRipperService: ripper }));

import NotificationWatcher, { NOTIFICATION_POLL_MS } from '@/components/shell/NotificationWatcher';
import { publishRipperJobs, resetRipperJobsStore } from '@/store/useRipperJobsStore';
import { resetNotificationPrefsStore } from '@/store/useNotificationPrefsStore';
import { ANNOUNCED_STORAGE_KEY, PREFS_STORAGE_KEY } from '@/service/notifications/notificationModel';
import type { RipJob } from '@/types/disc-ripper/DiscRipper.type';

interface Shown { title: string; options: NotificationOptions; onclick: (() => void) | null; close: () => void }
let shown: Shown[] = [];
let permission: NotificationPermission = 'granted';

class FakeNotification {
  static get permission() { return permission; }
  static requestPermission = vi.fn(async () => permission);
  onclick: (() => void) | null = null;
  close = vi.fn();
  constructor(title: string, options: NotificationOptions) {
    shown.push(this as unknown as Shown);
    Object.assign(this, { title, options });
  }
}

const rip = (id: string, status: RipJob['status'], updated = 't1') =>
  ({ id, status, title: 'Alien', year: 1979, media_type: 'movie', updated_at: updated, created_at: 't0', error: null }) as RipJob;

const queue = (needsReview: number) => ({ total: needsReview, counts: { needs_review: needsReview }, recent: [] });

function enable(kinds = { rips: true, inbox: true, jobs: true }) {
  window.localStorage.setItem(PREFS_STORAGE_KEY, JSON.stringify({ enabled: true, kinds }));
}

async function flush() {
  await act(async () => { await Promise.resolve(); });
  await act(async () => { await Promise.resolve(); });
}

describe('NotificationWatcher', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    shown = [];
    permission = 'granted';
    push.mockReset();
    window.localStorage.clear();
    (window as any).Notification = FakeNotification;
    resetNotificationPrefsStore();
    resetRipperJobsStore();
    ingress.getQueueStatus.mockReset().mockResolvedValue(queue(0));
    system.getBackgroundJobs.mockReset().mockResolvedValue([]);
    ripper.listJobs.mockReset().mockResolvedValue([]);
  });

  afterEach(() => {
    vi.useRealTimers();
    delete (window as any).Notification;
  });

  it('does nothing, and polls nothing, while notifications are off', async () => {
    render(<NotificationWatcher />);
    act(() => publishRipperJobs([rip('a', 'ripping')]));
    act(() => publishRipperJobs([rip('a', 'done')]));
    await flush();
    expect(shown).toHaveLength(0);
    expect(ingress.getQueueStatus).not.toHaveBeenCalled();
    expect(system.getBackgroundJobs).not.toHaveBeenCalled();
    expect(ripper.listJobs).not.toHaveBeenCalled();
  });

  it('does nothing without the browser\'s permission', async () => {
    enable();
    permission = 'denied';
    render(<NotificationWatcher />);
    act(() => publishRipperJobs([rip('a', 'ripping')]));
    act(() => publishRipperJobs([rip('a', 'done')]));
    await flush();
    expect(shown).toHaveLength(0);
    expect(ingress.getQueueStatus).not.toHaveBeenCalled();
  });

  it('announces a rip that finishes, not one that had already finished, and opens the Rip page on click', async () => {
    enable();
    render(<NotificationWatcher />);
    act(() => publishRipperJobs([rip('old', 'failed'), rip('a', 'ripping')]));
    expect(shown).toHaveLength(0);

    act(() => publishRipperJobs([rip('old', 'failed'), rip('a', 'done', 't2')]));
    expect(shown.map((n) => n.title)).toEqual(['Rip finished']);

    const focus = vi.spyOn(window, 'focus').mockImplementation(() => {});
    act(() => shown[0].onclick?.());
    expect(focus).toHaveBeenCalled();
    expect(push).toHaveBeenCalledWith('/rip');
    expect(shown[0].close).toHaveBeenCalled();
  });

  it('does not repeat an announced event after a reload', async () => {
    enable();
    const first = render(<NotificationWatcher />);
    act(() => publishRipperJobs([rip('a', 'ripping')]));
    act(() => publishRipperJobs([rip('a', 'failed', 't2')]));
    expect(shown).toHaveLength(1);
    expect(Object.keys(JSON.parse(window.localStorage.getItem(ANNOUNCED_STORAGE_KEY) ?? '{}'))).toEqual(['rip:a:failed:t2']);
    first.unmount();

    // A second tab (or a reload that happened to catch the same change) sees the same event.
    resetNotificationPrefsStore();
    resetRipperJobsStore();
    render(<NotificationWatcher />);
    act(() => publishRipperJobs([rip('a', 'ripping')]));
    act(() => publishRipperJobs([rip('a', 'failed', 't2')]));
    expect(shown).toHaveLength(1);
  });

  it('sends one Inbox notice for a batch and one for a new job failure, from one light poll', async () => {
    enable();
    ingress.getQueueStatus
      .mockResolvedValueOnce(queue(4))
      .mockResolvedValueOnce(queue(7))
      .mockResolvedValueOnce(queue(10))
      .mockResolvedValue(queue(10));
    system.getBackgroundJobs
      .mockResolvedValueOnce([])
      .mockResolvedValue([{ id: 'inventory', label: 'Library check', result: 'failed', lastError: 'share not mounted', lastErrorAt: 't9' }]);

    render(<NotificationWatcher />);
    await flush(); // baseline: 4 waiting, no failures
    expect(shown).toHaveLength(0);

    await act(async () => { await vi.advanceTimersByTimeAsync(NOTIFICATION_POLL_MS); });
    expect(shown.map((n) => n.title)).toEqual(['Background job failed']);

    await act(async () => { await vi.advanceTimersByTimeAsync(NOTIFICATION_POLL_MS); });
    await act(async () => { await vi.advanceTimersByTimeAsync(NOTIFICATION_POLL_MS); });
    const inbox = shown.filter((n) => n.title === 'New files in the Inbox');
    expect(inbox).toHaveLength(1);
    expect(inbox[0].options.body).toBe('6 new files need review.');
    expect(ingress.getQueueStatus).toHaveBeenCalledTimes(4);

    act(() => inbox[0].onclick?.());
    expect(push).toHaveBeenCalledWith('/inbox');
  });

  it('keeps checking slowly in a background tab, and announces what happens there', async () => {
    enable();
    const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
    ripper.listJobs
      .mockResolvedValueOnce([rip('a', 'ripping')])
      .mockResolvedValue([rip('a', 'done', 't2')]);
    ingress.getQueueStatus.mockResolvedValueOnce(queue(1)).mockResolvedValueOnce(queue(3)).mockResolvedValue(queue(3));

    render(<NotificationWatcher />);
    await flush(); // first hidden check: the baselines
    expect(ripper.listJobs).toHaveBeenCalledTimes(1);
    expect(ingress.getQueueStatus).toHaveBeenCalledTimes(1);
    expect(shown).toHaveLength(0);

    // Hidden, a 30 s tick is skipped: about once a minute only.
    await act(async () => { await vi.advanceTimersByTimeAsync(NOTIFICATION_POLL_MS); });
    expect(ripper.listJobs).toHaveBeenCalledTimes(1);

    await act(async () => { await vi.advanceTimersByTimeAsync(NOTIFICATION_POLL_MS); });
    expect(ripper.listJobs).toHaveBeenCalledTimes(2);
    expect(shown.map((n) => n.title)).toEqual(['Rip finished']);

    await act(async () => { await vi.advanceTimersByTimeAsync(NOTIFICATION_POLL_MS * 2); });
    expect(shown.map((n) => n.title)).toEqual(['Rip finished', 'New files in the Inbox']);
    expect(shown[1].options.body).toBe('2 new files need review.');
    visibility.mockRestore();
  });

  it('polls nothing in a background tab while notifications are off', async () => {
    const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
    render(<NotificationWatcher />);
    await act(async () => { await vi.advanceTimersByTimeAsync(NOTIFICATION_POLL_MS * 6); });
    expect(ripper.listJobs).not.toHaveBeenCalled();
    expect(ingress.getQueueStatus).not.toHaveBeenCalled();
    expect(system.getBackgroundJobs).not.toHaveBeenCalled();
    visibility.mockRestore();
  });

  it('carries the baseline from a visible tab into a background one: no repeat, nothing missed', async () => {
    enable({ rips: true, inbox: false, jobs: false });
    const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');
    render(<NotificationWatcher />);
    // Visible: the sidebar's poll feeds it; the watcher does not read the ripper itself.
    act(() => publishRipperJobs([rip('old', 'done'), rip('a', 'ripping'), rip('b', 'ripping')]));
    act(() => publishRipperJobs([rip('old', 'done'), rip('a', 'done', 't2'), rip('b', 'ripping')]));
    await act(async () => { await vi.advanceTimersByTimeAsync(NOTIFICATION_POLL_MS); });
    expect(ripper.listJobs).not.toHaveBeenCalled();
    expect(shown.map((n) => n.options.tag)).toEqual(['rip:a:done:t2']);

    // Hidden: the same jobs come back, then b fails.
    visibility.mockReturnValue('hidden');
    ripper.listJobs
      .mockResolvedValueOnce([rip('old', 'done'), rip('a', 'done', 't2'), rip('b', 'ripping')])
      .mockResolvedValue([rip('old', 'done'), rip('a', 'done', 't2'), rip('b', 'failed', 't3')]);
    await act(async () => { await vi.advanceTimersByTimeAsync(NOTIFICATION_POLL_MS); });
    expect(ripper.listJobs).toHaveBeenCalledTimes(1);
    expect(shown).toHaveLength(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(NOTIFICATION_POLL_MS * 2); });
    expect(shown.map((n) => n.options.tag)).toEqual(['rip:a:done:t2', 'rip:b:failed:t3']);

    // Visible again: the sidebar's next answer repeats nothing.
    visibility.mockReturnValue('visible');
    act(() => publishRipperJobs([rip('old', 'done'), rip('a', 'done', 't2'), rip('b', 'failed', 't3')]));
    expect(shown).toHaveLength(2);
    visibility.mockRestore();
  });

  it('respects the per-kind switches', async () => {
    enable({ rips: false, inbox: false, jobs: false });
    render(<NotificationWatcher />);
    act(() => publishRipperJobs([rip('a', 'ripping')]));
    act(() => publishRipperJobs([rip('a', 'done', 't2')]));
    await flush();
    expect(shown).toHaveLength(0);
    expect(ingress.getQueueStatus).not.toHaveBeenCalled();
  });
});
