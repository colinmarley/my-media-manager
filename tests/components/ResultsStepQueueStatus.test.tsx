/** W12: rip results ask the Inbox about their own files only, and stop asking while hidden. */
import React from 'react';
import { act, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { RipJob } from '@/types/disc-ripper/DiscRipper.type';

const ripper = vi.hoisted(() => ({
  getFileDuration: vi.fn(),
  getJobAnalysis: vi.fn(),
  getJobTitles: vi.fn(),
  streamUrl: vi.fn(() => '/stream'),
  renameFile: vi.fn(),
  analyzeJob: vi.fn(),
}));
vi.mock('@/service/disc-ripper/DiscRipperService', () => ({ DiscRipperService: ripper }));
const ingress = vi.hoisted(() => ({ getQueueStatusMap: vi.fn() }));
vi.mock('@/service/ingress/IngressAutomationService', () => ({ default: ingress }));

import ResultsStep, { QUEUE_STATUS_POLL_MS } from '@/app/rip/_components/ResultsStep';

const paths = ['/rips/Alien (1979)/Alien (1979).mkv', '/rips/Alien (1979)/Alien (1979)-trailer.mkv'];
const job = {
  id: 'j1', created_at: '2026-11-20T10:00:00Z', updated_at: '2026-11-20T11:00:00Z', disc_type: 'dvd',
  media_type: 'movie', title: 'Alien', year: 1979, imdb_id: null, season: null, mkv_title_indices: [0, 1],
  episode_map: null, status: 'done', progress: 100, error: null, rip_dir: null, output_paths: paths,
  catalog_disc_id: 'd1', title_content_types: null,
} as RipJob;

let visibility: DocumentVisibilityState = 'visible';
const advance = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });

describe('ResultsStep Inbox status', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    visibility = 'visible';
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => visibility });
    ripper.getFileDuration.mockResolvedValue(null);
    ripper.getJobAnalysis.mockResolvedValue(null);
    ripper.getJobTitles.mockResolvedValue([]);
    ingress.getQueueStatusMap.mockResolvedValue({
      [paths[0]]: { status: 'pending', queue_item_id: 'q1' },
      [paths[1]]: { status: 'completed', queue_item_id: 'q2' },
    });
  });

  afterEach(() => {
    Object.values(ripper).forEach((fn) => fn.mockReset());
    ingress.getQueueStatusMap.mockReset();
    vi.useRealTimers();
  });

  it('asks only about this job\'s files and shows their status', async () => {
    render(<ResultsStep jobs={[job]} selectedJobId="j1" onSelectJob={vi.fn()} onQueued={vi.fn()} onRetry={vi.fn()} />);
    await advance(0);

    expect(ingress.getQueueStatusMap).toHaveBeenCalledWith(paths);
    expect(screen.getByText('Alien (1979).mkv — pending')).toBeInTheDocument();
    expect(screen.getByText('Alien (1979)-trailer.mkv — completed')).toBeInTheDocument();
  });

  it('keeps checking while a file is still being filed, but not while the tab is hidden', async () => {
    render(<ResultsStep jobs={[job]} selectedJobId="j1" onSelectJob={vi.fn()} onQueued={vi.fn()} onRetry={vi.fn()} />);
    await advance(0);
    ingress.getQueueStatusMap.mockClear();

    await advance(QUEUE_STATUS_POLL_MS);
    expect(ingress.getQueueStatusMap).toHaveBeenCalledTimes(1);

    visibility = 'hidden';
    await advance(3 * QUEUE_STATUS_POLL_MS);
    expect(ingress.getQueueStatusMap).toHaveBeenCalledTimes(1);

    visibility = 'visible';
    await advance(QUEUE_STATUS_POLL_MS);
    expect(ingress.getQueueStatusMap).toHaveBeenCalledTimes(2);
  });
});
