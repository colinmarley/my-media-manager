'use client';

import React from 'react';
import { Box, Button } from '@mui/material';
import { Refresh } from '@mui/icons-material';
import type {
  IngressProcessingState,
  IngressQueueStatus,
  IngressWatcherStatus,
} from '@/service/ingress/IngressAutomationService';
import StatusChip, { resolveStatus } from '@/components/ui/StatusChip';

/** Statuses worth a chip above the list; finished and closed files are not waiting on anyone. */
const WAITING_STATUSES = ['needs_review', 'pending', 'processing', 'auto_assigned', 'failed'];

export function watcherLabel(watcher: IngressWatcherStatus | null): string {
  if (!watcher?.is_running) return 'Watcher stopped';
  const count = watcher.watched_paths?.length || 0;
  return `Watching ${count} folder${count === 1 ? '' : 's'}`;
}

/** Chip text when queued files are not being matched automatically; null while they are (or unknown). */
export function processingPausedLabel(processing: IngressProcessingState | undefined | null): string | null {
  if (!processing || processing.active) return null;
  if (processing.reason === 'auto_process_disabled') return 'Automatic matching is off on the server';
  if (processing.reason === 'watcher_not_running') return 'Matching paused: the watcher is down';
  return 'Matching paused while the watcher is stopped';
}

type Props = {
  watcher: IngressWatcherStatus | null;
  queueStatus: IngressQueueStatus | null;
  health: Record<string, any> | null;
  working: boolean;
  onRefresh: () => void;
};

/** One line of state above the file list: is the watcher on, and how many files wait in each state. */
const IngressStatusStrip: React.FC<Props> = ({ watcher, queueStatus, health, working, onRefresh }) => {
  const missingPaths = (health?.ingress_paths || []).filter((p: any) => !p.exists);
  const paused = processingPausedLabel(queueStatus?.processing);
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap', mb: 2 }}>
      <StatusChip status={watcher?.is_running ? 'running' : 'stopped'} label={watcherLabel(watcher)} />
      {paused && <StatusChip status="stopped" label={paused} />}
      {WAITING_STATUSES.filter((status) => (queueStatus?.counts?.[status] || 0) > 0).map((status) => (
        <StatusChip
          key={status}
          status={status}
          label={`${resolveStatus(status).label}: ${queueStatus?.counts?.[status]}`}
        />
      ))}
      {missingPaths.map((p: any) => (
        <StatusChip key={p.path} status="error" label={`Folder not reachable: ${p.path}`} />
      ))}
      <Box sx={{ flexGrow: 1 }} />
      <Button size="small" startIcon={<Refresh />} onClick={onRefresh} disabled={working}>
        Refresh
      </Button>
    </Box>
  );
};

export default IngressStatusStrip;
