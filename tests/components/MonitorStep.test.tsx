/** W11: the rip monitor shows how far a job is, and says when a stop or a retry did not work. */
import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { RipJob } from '@/types/disc-ripper/DiscRipper.type';
import { ApiError } from '@/service/api/apiErrors';

const ripper = vi.hoisted(() => ({
  stopJob: vi.fn(),
  retryJob: vi.fn(),
  getJobAnalysis: vi.fn(),
  analyzeJob: vi.fn(),
  logStreamUrl: vi.fn(() => '/log'),
}));
vi.mock('@/service/disc-ripper/DiscRipperService', () => ({ DiscRipperService: ripper }));

import MonitorStep from '@/app/rip/_components/MonitorStep';
import { ripProgressPercent } from '@/app/rip/_components/discRipperUtils';

const job = (over: Partial<RipJob>): RipJob => ({
  id: 'j1', created_at: '2026-11-20T10:00:00Z', updated_at: '2026-11-20T10:05:00Z',
  disc_type: 'dvd', media_type: 'movie', title: 'Alien', year: 1979, imdb_id: null, season: null,
  mkv_title_indices: [0], episode_map: null, status: 'ripping', progress: 0, error: null,
  rip_dir: null, output_paths: [], catalog_disc_id: null, title_content_types: null, ...over,
});

const renderMonitor = (jobs: RipJob[], props: Partial<React.ComponentProps<typeof MonitorStep>> = {}) => render(
  <MonitorStep jobs={jobs} serviceError="" onRefresh={vi.fn()} onViewResults={vi.fn()} onRetry={vi.fn()} {...props} />,
);

describe('MonitorStep progress', () => {
  beforeEach(() => Object.values(ripper).forEach((fn) => fn.mockReset()));

  it('shows the whole-job percent as reported (0-100, never multiplied) with the status in words', () => {
    renderMonitor([job({ progress: 42.6 })]);

    const bar = screen.getByRole('progressbar', { name: /Alien: Copying from the disc, 43%/ });
    expect(bar).toHaveAttribute('aria-valuenow', '43');
    expect(screen.getByText('Copying from the disc · 43%')).toBeInTheDocument();
  });

  it('reads delivery as moving the files, up to 100%', () => {
    renderMonitor([job({ status: 'delivering', progress: 100 })]);
    expect(screen.getByText('Moving the files into the library · 100%')).toBeInTheDocument();
  });

  it('shows no bar for a finished job', () => {
    renderMonitor([job({ status: 'done', progress: 100 })]);
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
  });

  it('keeps odd values in range', () => {
    expect(ripProgressPercent(0.5)).toBe(1);
    expect(ripProgressPercent(140)).toBe(100);
    expect(ripProgressPercent(-3)).toBe(0);
    expect(ripProgressPercent(undefined)).toBe(0);
  });
});

describe('MonitorStep stop and retry errors', () => {
  beforeEach(() => {
    Object.values(ripper).forEach((fn) => fn.mockReset());
    ripper.getJobAnalysis.mockResolvedValue(null);
  });

  it('says so when the ripper answers that the job could not be stopped', async () => {
    ripper.stopJob.mockRejectedValue(
      new ApiError(409, JSON.stringify({ detail: 'The job is already delivering and cannot be stopped.' })),
    );
    const onRefresh = vi.fn();
    renderMonitor([job({ progress: 10 })], { onRefresh });

    fireEvent.click(screen.getByRole('button', { name: 'Cancel job' }));
    fireEvent.click(screen.getByRole('button', { name: 'Stop Rip' }));

    expect(await screen.findByText('The rip could not be stopped: The job is already delivering and cannot be stopped.')).toBeInTheDocument();
    expect(ripper.stopJob).toHaveBeenCalledWith('j1');
    expect(onRefresh).toHaveBeenCalled();
  });

  it('says so when a retry fails, and does not move on as if it had started', async () => {
    ripper.retryJob.mockRejectedValue(new Error('Network Error'));
    const onRetry = vi.fn();
    renderMonitor([job({ status: 'failed', error: 'Read error' })], { onRetry });

    fireEvent.click(screen.getByRole('button', { name: 'Retry job with same settings' }));

    expect(await screen.findByText('The rip could not be started again: Network Error')).toBeInTheDocument();
    expect(onRetry).not.toHaveBeenCalled();
  });

  it('moves on after a retry that worked', async () => {
    ripper.retryJob.mockResolvedValue(job({ status: 'queued' }));
    const onRetry = vi.fn();
    renderMonitor([job({ status: 'cancelled' })], { onRetry });

    fireEvent.click(screen.getByRole('button', { name: 'Retry job with same settings' }));

    await waitFor(() => expect(onRetry).toHaveBeenCalledWith('j1'));
    expect(screen.queryByText(/could not be started again/)).not.toBeInTheDocument();
  });
});
