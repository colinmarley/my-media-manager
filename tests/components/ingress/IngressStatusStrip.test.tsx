import { describe, expect, it } from 'vitest';
import React from 'react';
import { render, screen } from '@testing-library/react';

import IngressStatusStrip, {
  processingPausedLabel,
} from '@/app/inbox/_components/ingress/IngressStatusStrip';
import type {
  IngressQueueStatus,
  IngressWatcherStatus,
} from '@/service/ingress/IngressAutomationService';

const watcherStopped: IngressWatcherStatus = {
  is_running: false,
  watched_paths: ['/data/ingress'],
  pending_count: 0,
  queue_count: 2,
  processed_event_count: 0,
};

const pausedQueue: IngressQueueStatus = {
  total: 2,
  counts: { pending: 2 },
  recent: [],
  processing: { active: false, reason: 'watcher_stopped' },
};

describe('IngressStatusStrip', () => {
  it('says that a stopped watcher also pauses matching of the queued files', () => {
    render(
      <IngressStatusStrip watcher={watcherStopped} queueStatus={pausedQueue} health={null} working={false}
        onRefresh={() => undefined} />
    );

    expect(screen.getByText('Watcher stopped')).toBeInTheDocument();
    expect(screen.getByText('Matching paused while the watcher is stopped')).toBeInTheDocument();
  });

  it('shows no pause chip while files are being matched, or when an older backend does not say', () => {
    const { rerender } = render(
      <IngressStatusStrip watcher={{ ...watcherStopped, is_running: true }}
        queueStatus={{ ...pausedQueue, processing: { active: true, reason: null } }}
        health={null} working={false} onRefresh={() => undefined} />
    );
    expect(screen.queryByText(/matching paused/i)).not.toBeInTheDocument();

    rerender(
      <IngressStatusStrip watcher={watcherStopped} queueStatus={{ total: 0, counts: {}, recent: [] }}
        health={null} working={false} onRefresh={() => undefined} />
    );
    expect(screen.queryByText(/matching paused/i)).not.toBeInTheDocument();
  });

  it('names each reason', () => {
    expect(processingPausedLabel({ active: false, reason: 'auto_process_disabled' }))
      .toBe('Automatic matching is off on the server');
    expect(processingPausedLabel({ active: false, reason: 'watcher_not_running' }))
      .toBe('Matching paused: the watcher is down');
    expect(processingPausedLabel(undefined)).toBeNull();
  });
});
