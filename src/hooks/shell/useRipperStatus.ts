'use client';

import { useEffect, useState } from 'react';
import { DiscRipperService, type RipJob } from '@/service/disc-ripper/DiscRipperService';
import type { StatusTone } from '@/theme/tokens';
import { publishRipperJobs } from '@/store/useRipperJobsStore';

export const RIPPER_POLL_MS = 10_000;

/**
 * The newest `updated_at` (the ripper's own clock) among the failed jobs the person has seen on
 * the Rip page. Kept per browser; only a failure newer than this turns the dot red.
 */
export const RIP_FAILURES_SEEN_KEY = 'mmm.ripper.failuresSeenThrough';

export interface RipperStatus {
  tone: StatusTone;
  label: string;
}

const ACTIVE = ['queued', 'ripping', 'delivering'];

function jobTime(job: RipJob): number {
  const t = Date.parse(job.updated_at || job.created_at);
  return Number.isNaN(t) ? 0 : t;
}

export function readFailuresSeenThrough(): number | null {
  try {
    const value = window.localStorage.getItem(RIP_FAILURES_SEEN_KEY);
    const n = value ? Number(value) : NaN;
    return Number.isFinite(n) ? n : null;
  } catch {
    return null;
  }
}

/** Remember every failure in `jobs` as seen. Called while the Rip page is open. */
export function markFailuresSeen(jobs: RipJob[]): number | null {
  const newest = Math.max(0, ...jobs.filter((j) => j.status === 'failed').map(jobTime));
  const previous = readFailuresSeenThrough() ?? 0;
  const through = Math.max(newest, previous);
  try {
    window.localStorage.setItem(RIP_FAILURES_SEEN_KEY, String(through));
  } catch {
    // Storage blocked: the dot then clears only for this page load.
  }
  return through;
}

/**
 * Red means "a rip failed and you have not looked yet": a failed job newer than the failures
 * seen on the Rip page. With nothing recorded yet (a new browser), only the most recent
 * finished job counts, so an old failure in the history does not keep the dot red forever.
 * An unreachable ripper is grey ("not reachable"), not red. A new failure beats a running rip.
 */
export function ripperStatusFromJobs(jobs: RipJob[] | null, seenThrough: number | null = null): RipperStatus {
  if (jobs === null) return { tone: 'neutral', label: 'Ripper not reachable' };
  const failed = jobs.filter((j) => j.status === 'failed');
  let unseenFailure: boolean;
  if (seenThrough === null) {
    const finished = jobs.filter((j) => !ACTIVE.includes(j.status)).sort((a, b) => jobTime(b) - jobTime(a));
    unseenFailure = finished[0]?.status === 'failed';
  } else {
    unseenFailure = failed.some((j) => jobTime(j) > seenThrough);
  }
  if (unseenFailure) return { tone: 'error', label: 'A rip failed' };
  if (jobs.some((j) => ACTIVE.includes(j.status))) return { tone: 'warning', label: 'Ripping' };
  return { tone: 'success', label: 'Ripper idle' };
}

/**
 * Polls the disc ripper's job list every 10 s while the tab is visible, and shares each answer
 * through useRipperJobsStore (notifications, the Home checklist). While `onRipPage`,
 * the failures it sees count as looked at, which clears the red dot.
 */
export default function useRipperStatus(enabled = true, onRipPage = false): RipperStatus {
  const [jobs, setJobs] = useState<RipJob[] | null>(null);
  const [checked, setChecked] = useState(false);
  const [seenThrough, setSeenThrough] = useState<number | null>(null);

  useEffect(() => {
    setSeenThrough(readFailuresSeenThrough());
  }, []);

  useEffect(() => {
    if (onRipPage && jobs) setSeenThrough(markFailuresSeen(jobs));
  }, [onRipPage, jobs]);

  useEffect(() => {
    if (!enabled) return undefined;
    let cancelled = false;
    let inFlight = false;
    const load = () => {
      if (inFlight) return;
      if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return;
      inFlight = true;
      Promise.resolve()
        .then(() => DiscRipperService.listJobs())
        .then((next) => {
          if (cancelled) return;
          setJobs(next);
          publishRipperJobs(next);
        })
        .catch(() => {
          if (cancelled) return;
          setJobs(null);
          publishRipperJobs(null);
        })
        .finally(() => {
          inFlight = false;
          if (!cancelled) setChecked(true);
        });
    };
    load();
    const interval = setInterval(load, RIPPER_POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, [enabled]);

  if (!checked) return { tone: 'neutral', label: 'Checking the ripper' };
  return ripperStatusFromJobs(jobs, seenThrough);
}
