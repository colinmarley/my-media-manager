/**
 * W12: the Inbox polls the small status answers often and the heavy list only when the counts
 * change (or once a minute), pauses while the tab is hidden, and never overlaps its requests.
 */
import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const svc = vi.hoisted(() => ({
  getConfig: vi.fn(),
  getWatcherStatus: vi.fn(),
  getQueueStatus: vi.fn(),
  getQueueItems: vi.fn(),
  getHistory: vi.fn(),
  getHealth: vi.fn(),
  updateConfig: vi.fn(),
}));
vi.mock('@/service/ingress/IngressAutomationService', () => ({ default: svc }));

import useIngressStatus, { FAST_REFRESH_MS, LIST_REFRESH_MS, queueChangeSignature } from '@/hooks/ingress/useIngressStatus';

const config = {
  defaultIngressPaths: ['/ingest'], autoProcessEnabled: true, autoProcessIntervalSeconds: 2,
  autoAssignThreshold: 80, autoOrganizeEnabled: true, fileStabilityWaitSeconds: 10, debounceSeconds: 5,
  jellyfinDestBase: '/library', defaultMetadataSource: 'library_then_omdb',
};
let queueStatus = { total: 2, counts: { pending: 2 }, recent: [] as Array<Record<string, unknown>> };

let visibility: DocumentVisibilityState = 'visible';
const setVisibility = (next: DocumentVisibilityState) => {
  visibility = next;
  document.dispatchEvent(new Event('visibilitychange'));
};

const calls = () => Object.fromEntries(Object.entries(svc).map(([name, fn]) => [name, fn.mock.calls.length]));
const resetCalls = () => Object.values(svc).forEach((fn) => fn.mockClear());
const advance = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });

describe('useIngressStatus polling', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    visibility = 'visible';
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => visibility });
    queueStatus = { total: 2, counts: { pending: 2 }, recent: [] };
    svc.getConfig.mockResolvedValue(config);
    svc.getWatcherStatus.mockResolvedValue({ is_running: true, watched_paths: [], pending_count: 0, queue_count: 0, processed_event_count: 0 });
    svc.getQueueStatus.mockImplementation(async () => queueStatus);
    svc.getQueueItems.mockResolvedValue([]);
    svc.getHistory.mockResolvedValue([]);
    svc.getHealth.mockResolvedValue({ ok: true });
  });

  afterEach(() => {
    Object.values(svc).forEach((fn) => fn.mockReset());
    vi.useRealTimers();
  });

  it('on an idle Inbox, asks for the counts every 5 s and the full list once a minute', async () => {
    renderHook(() => useIngressStatus());
    await advance(0);
    expect(calls()).toMatchObject({ getConfig: 1, getQueueItems: 1, getHistory: 1, getHealth: 1 });
    resetCalls();

    await advance(LIST_REFRESH_MS);

    const ticks = LIST_REFRESH_MS / FAST_REFRESH_MS; // 12
    expect(calls()).toMatchObject({
      getWatcherStatus: ticks,
      getQueueStatus: ticks,
      getQueueItems: 1,
      getHistory: 1,
      getHealth: 1,
      getConfig: 0,
    });
    const total = Object.values(calls()).reduce((a, b) => a + b, 0);
    expect(total).toBe(2 * ticks + 3); // 27 a minute, was 6 every 4 s = 90
  });

  it('reloads the list as soon as the counts change', async () => {
    const { result } = renderHook(() => useIngressStatus());
    await advance(0);
    resetCalls();

    await advance(FAST_REFRESH_MS);
    expect(svc.getQueueItems).not.toHaveBeenCalled();

    queueStatus = { total: 3, counts: { pending: 3 }, recent: [] };
    svc.getQueueItems.mockResolvedValue([{ id: 'new', file_path: '/ingest/a.mkv', file_name: 'a.mkv', status: 'pending', attempts: 0, queued_at: 1 }]);
    await advance(FAST_REFRESH_MS);
    expect(svc.getQueueItems).toHaveBeenCalledTimes(1);
    expect(result.current.queueItems.map((i) => i.id)).toEqual(['new']);
  });

  it('stops polling while the tab is hidden and refreshes everything when it is shown', async () => {
    renderHook(() => useIngressStatus());
    await advance(0);
    resetCalls();

    setVisibility('hidden');
    await advance(5 * FAST_REFRESH_MS);
    expect(Object.values(calls()).reduce((a, b) => a + b, 0)).toBe(0);

    await act(async () => { setVisibility('visible'); });
    await advance(0);
    expect(calls()).toMatchObject({ getConfig: 1, getQueueStatus: 1, getQueueItems: 1, getHistory: 1 });
  });

  it('skips a tick while the previous request is still in flight', async () => {
    renderHook(() => useIngressStatus());
    await advance(0);
    resetCalls();

    let release: (value: unknown) => void = () => {};
    svc.getQueueStatus.mockImplementationOnce(() => new Promise((resolve) => { release = resolve; }));
    await advance(FAST_REFRESH_MS); // starts the slow request
    await advance(3 * FAST_REFRESH_MS); // three ticks while it hangs
    expect(svc.getQueueStatus).toHaveBeenCalledTimes(1);

    await act(async () => { release(queueStatus); });
    await advance(FAST_REFRESH_MS);
    expect(svc.getQueueStatus).toHaveBeenCalledTimes(2);
  });

  it('an explicit refresh after an action waits for the tick in flight, then loads the list', async () => {
    const { result } = renderHook(() => useIngressStatus());
    await advance(0);
    resetCalls();

    let release: (value: unknown) => void = () => {};
    svc.getQueueStatus.mockImplementationOnce(() => new Promise((resolve) => { release = resolve; }));
    await advance(FAST_REFRESH_MS);

    let done = false;
    act(() => { void result.current.refreshAll().then(() => { done = true; }); });
    await advance(0);
    expect(done).toBe(false);

    await act(async () => { release(queueStatus); });
    await advance(0);
    expect(done).toBe(true);
    expect(svc.getQueueItems).toHaveBeenCalledTimes(1);
  });

  it('keeps an edited threshold instead of resetting it on every refresh', async () => {
    const { result } = renderHook(() => useIngressStatus());
    await advance(0);
    act(() => result.current.setEditThreshold(55));
    await act(async () => { await result.current.refreshAll(); });
    expect(result.current.editThreshold).toBe(55);
  });
});

describe('queueChangeSignature', () => {
  it('changes with the counts and the newest processing entry', () => {
    const base = { total: 1, counts: { pending: 1 }, recent: [{ id: 'h1' }] };
    expect(queueChangeSignature(base)).toBe(queueChangeSignature({ ...base }));
    expect(queueChangeSignature(base)).not.toBe(queueChangeSignature({ ...base, counts: { completed: 1 } }));
    expect(queueChangeSignature(base)).not.toBe(queueChangeSignature({ ...base, recent: [{ id: 'h1' }, { id: 'h2' }] }));
  });
});
