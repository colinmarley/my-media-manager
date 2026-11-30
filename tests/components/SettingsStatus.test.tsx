import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const get = vi.fn();
const post = vi.fn();
vi.mock('@/service/api/apiClient', async () => {
  const actual = await vi.importActual<typeof import('../../src/service/api/apiClient')>(
    '../../src/service/api/apiClient',
  );
  return {
    ...actual,
    api: {
      ...actual.api,
      get: (...args: unknown[]) => get(...args),
      post: (...args: unknown[]) => post(...args),
    },
  };
});

import ConnectionsCard from '../../src/app/settings/_components/ConnectionsCard';
import BackgroundJobsCard, { jobState } from '../../src/app/settings/_components/BackgroundJobsCard';
import ExportSection from '../../src/app/settings/_components/ExportSection';
import { statusTime, type BackgroundJob } from '../../src/service/system/SystemStatusService';
import {
  RIPPER_UNREACHABLE_MESSAGE, ripperErrorMessage, ripperIsUnreachable,
} from '../../src/app/rip/_components/discRipperUtils';

const NOW = '2026-11-30T10:00:00+00:00';

const check = (over: Record<string, unknown>) => ({
  id: 'x', label: 'X', status: 'ok', detail: null, error: null, checkedAt: NOW,
  lastOkAt: NOW, lastError: null, lastErrorAt: null, ...over,
});

const job = (over: Partial<BackgroundJob>): BackgroundJob => ({
  id: 'j', label: 'Job', description: 'Does a thing', enabled: true, note: null, running: false,
  lastStartedAt: null, lastFinishedAt: null, result: null, summary: null, lastError: null, lastErrorAt: null,
  ...over,
});

describe('ConnectionsCard', () => {
  beforeEach(() => {
    post.mockReset();
  });

  it('shows each connection with its state and checks again on request', async () => {
    post.mockResolvedValue({
      checkedAt: NOW,
      connections: [
        check({ id: 'database', label: 'Database', detail: 'Answered in 3 ms' }),
        check({ id: 'disc_ripper', label: 'Disc ripper', status: 'unreachable', error: 'Could not connect.', lastOkAt: null }),
        check({ id: 'omdb', label: 'OMDb (metadata)', status: 'not_configured', detail: 'No OMDb key is set on the server.' }),
      ],
    });
    render(<ConnectionsCard />);

    const ripper = await screen.findByRole('listitem', { name: 'Disc ripper' });
    expect(within(ripper).getByText('Not reachable')).toBeTruthy();
    expect(within(ripper).getByText('Could not connect.')).toBeTruthy();
    expect(within(screen.getByRole('listitem', { name: 'Database' })).getByText('OK')).toBeTruthy();
    expect(within(screen.getByRole('listitem', { name: 'OMDb (metadata)' })).getByText('Not set up')).toBeTruthy();
    expect(screen.getByText('1 connection is not working right now.')).toBeTruthy();
    expect(post).toHaveBeenCalledWith('/api/system/connections', {}, expect.any(Number));

    fireEvent.click(screen.getByRole('button', { name: 'Check again' }));
    await waitFor(() => expect(post).toHaveBeenCalledTimes(2));
  });

  it('says so when the checks cannot run', async () => {
    post.mockRejectedValue(new Error('The server is not available right now. Try again in a moment.'));
    render(<ConnectionsCard />);
    expect(await screen.findByText('The server is not available right now. Try again in a moment.')).toBeTruthy();
  });
});

describe('BackgroundJobsCard', () => {
  beforeEach(() => {
    get.mockReset();
  });

  it('lists the jobs with their last result and error', async () => {
    get.mockResolvedValue({
      jobs: [
        job({ id: 'retention', label: 'Retention / purge', result: 'ok', summary: 'Deleted: 2 sessions', lastFinishedAt: NOW }),
        job({ id: 'inventory', label: 'Library check', result: 'failed', lastError: 'share not mounted', lastErrorAt: NOW }),
        job({ id: 'content_verify', label: 'Content check', enabled: false, note: 'Off on the server' }),
      ],
    });
    render(<BackgroundJobsCard />);
    const retention = await screen.findByRole('listitem', { name: 'Retention / purge' });
    expect(within(retention).getByText('OK')).toBeTruthy();
    expect(within(retention).getByText('Last result: Deleted: 2 sessions')).toBeTruthy();
    const inventory = screen.getByRole('listitem', { name: 'Library check' });
    expect(within(inventory).getByText('Failed')).toBeTruthy();
    expect(within(inventory).getByText(/share not mounted/)).toBeTruthy();
    expect(within(screen.getByRole('listitem', { name: 'Content check' })).getByText('Off')).toBeTruthy();
    expect(get).toHaveBeenCalledWith('/api/system/jobs');
  });

  it('names the state of a job', () => {
    expect(jobState(job({ running: true, result: 'failed' })).label).toBe('Running');
    expect(jobState(job({})).label).toBe('Not run yet');
    expect(jobState(job({ result: 'stopped' })).label).toBe('Stopped');
  });
});

describe('ExportSection', () => {
  it('links to both CSV downloads', () => {
    render(<ExportSection />);
    expect(screen.getByRole('link', { name: /Titles \(CSV\)/ }).getAttribute('href')).toBe('/api/backend/api/export/titles.csv');
    expect(screen.getByRole('link', { name: /Discs & Tapes \(CSV\)/ }).getAttribute('href')).toBe('/api/backend/api/export/media.csv');
  });
});

describe('statusTime', () => {
  it('shows a dash for no date', () => {
    expect(statusTime(null)).toBe('—');
    expect(statusTime('nope')).toBe('—');
    expect(statusTime(NOW)).not.toBe('—');
  });
});

describe('ripper errors in plain words', () => {
  it('replaces a 502 from the proxy with a sentence', () => {
    const err = Object.assign(new Error('Request failed with status code 502'), {
      isAxiosError: true, response: { status: 502, data: 'Disc ripper unreachable' },
    });
    expect(ripperIsUnreachable(err)).toBe(true);
    expect(ripperErrorMessage(err, 'fallback')).toBe(RIPPER_UNREACHABLE_MESSAGE);
  });

  it('treats no answer at all as unreachable', () => {
    const err = Object.assign(new Error('Network Error'), { isAxiosError: true, code: 'ERR_NETWORK', request: {} });
    expect(ripperErrorMessage(err, 'fallback')).toBe(RIPPER_UNREACHABLE_MESSAGE);
  });

  it('keeps the ripper\'s own reason for other failures', () => {
    const err = Object.assign(new Error('Request failed with status code 409'), {
      isAxiosError: true, response: { status: 409, data: { detail: 'A rip is already running.' } },
    });
    expect(ripperErrorMessage(err, 'fallback')).toBe('A rip is already running.');
  });
});
