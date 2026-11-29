'use client';

import React from 'react';
import { Box, Button } from '@mui/material';
import { Refresh } from '@mui/icons-material';
import type {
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
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap', mb: 2 }}>
      <StatusChip status={watcher?.is_running ? 'running' : 'stopped'} label={watcherLabel(watcher)} />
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
