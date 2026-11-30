/** W10: the ripper dot is red only for a failure the person has not looked at yet. */
import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { RipJob } from '@/types/disc-ripper/DiscRipper.type';

const listJobs = vi.hoisted(() => vi.fn());
vi.mock('@/service/disc-ripper/DiscRipperService', () => ({ DiscRipperService: { listJobs } }));

import useRipperStatus, {
  RIP_FAILURES_SEEN_KEY,
  RIPPER_POLL_MS,
  ripperStatusFromJobs,
} from '@/hooks/shell/useRipperStatus';

const job = (id: string, status: RipJob['status'], updatedAt: string): RipJob => ({
  id, status, updated_at: updatedAt, created_at: updatedAt,
} as RipJob);

const oldFailure = job('a', 'failed', '2026-11-01T10:00:00Z');
const laterDone = job('b', 'done', '2026-11-02T10:00:00Z');
const newFailure = job('c', 'failed', '2026-11-20T10:00:00Z');

describe('ripperStatusFromJobs', () => {
  it('is not red for an old failure followed by a good rip, on a browser that never opened the Rip page', () => {
    expect(ripperStatusFromJobs([oldFailure, laterDone], null).tone).toBe('success');
  });

  it('is red when the most recent finished job failed and nothing was seen yet', () => {
    expect(ripperStatusFromJobs([laterDone, newFailure], null)).toEqual({ tone: 'error', label: 'A rip failed' });
  });

  it('is red only for failures newer than the ones already seen', () => {
    const seen = Date.parse(oldFailure.updated_at);
    expect(ripperStatusFromJobs([oldFailure, laterDone], seen).tone).toBe('success');
    expect(ripperStatusFromJobs([oldFailure, laterDone, newFailure], seen).tone).toBe('error');
    expect(ripperStatusFromJobs([oldFailure, newFailure], Date.parse(newFailure.updated_at)).tone).toBe('success');
  });

  it('shows a calmer grey state when the ripper cannot be reached', () => {
    expect(ripperStatusFromJobs(null)).toEqual({ tone: 'neutral', label: 'Ripper not reachable' });
  });

  it('shows a running rip, and an unseen failure beats it', () => {
    const running = job('r', 'ripping', '2026-11-21T10:00:00Z');
    expect(ripperStatusFromJobs([laterDone, running], null).tone).toBe('warning');
    expect(ripperStatusFromJobs([newFailure, running], 0).tone).toBe('error');
  });
});

describe('useRipperStatus', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    listJobs.mockReset();
    window.localStorage.clear();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('clears the red dot once the Rip page has been open, and remembers it', async () => {
    listJobs.mockResolvedValue([laterDone, newFailure]);

    const { result, rerender } = renderHook(({ onRipPage }) => useRipperStatus(true, onRipPage), {
      initialProps: { onRipPage: false },
    });
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(result.current.tone).toBe('error');

    rerender({ onRipPage: true });
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(result.current.tone).toBe('success');
    expect(Number(window.localStorage.getItem(RIP_FAILURES_SEEN_KEY))).toBe(Date.parse(newFailure.updated_at));

    rerender({ onRipPage: false });
    await act(async () => { await vi.advanceTimersByTimeAsync(RIPPER_POLL_MS); });
    expect(result.current.tone).toBe('success');

    // A later failure turns it red again.
    listJobs.mockResolvedValue([laterDone, newFailure, job('d', 'failed', '2026-11-25T10:00:00Z')]);
    await act(async () => { await vi.advanceTimersByTimeAsync(RIPPER_POLL_MS); });
    expect(result.current.tone).toBe('error');
  });

  it('starts from what this browser already saw', async () => {
    window.localStorage.setItem(RIP_FAILURES_SEEN_KEY, String(Date.parse(newFailure.updated_at)));
    listJobs.mockResolvedValue([oldFailure, newFailure]);

    const { result } = renderHook(() => useRipperStatus());
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(result.current.tone).toBe('success');
  });

  it('goes grey, not red, when the ripper stops answering', async () => {
    listJobs.mockRejectedValue(new Error('Network Error'));

    const { result } = renderHook(() => useRipperStatus());
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(result.current).toEqual({ tone: 'neutral', label: 'Ripper not reachable' });
  });
});
