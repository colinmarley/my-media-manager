'use client';

import React from 'react';
import Link from 'next/link';
import { Alert } from '@mui/material';
import { HealthAndSafety } from '@mui/icons-material';
import type {
  IngressQueueStatus,
  IngressWatcherStatus,
} from '@/service/ingress/IngressAutomationService';
import { getIngressBacklog, getIngressHealthFlags } from '@/service/ingress/ingressQueueModel';

type Props = {
  error: string | null;
  statusMessage: string | null;
  watcher: IngressWatcherStatus | null;
  queueStatus: IngressQueueStatus | null;
  health: Record<string, any> | null;
};

const IngressStatusAlerts: React.FC<Props> = ({ error, statusMessage, watcher, queueStatus, health }) => {
  const { ingressPathsHealthy, destHealthy } = getIngressHealthFlags(health);
  const { pending, needsReview, backlog } = getIngressBacklog(queueStatus);

  return (
    <>
      {error && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {error}
        </Alert>
      )}

      {statusMessage && (
        <Alert severity={watcher?.initial_queue?.last_error ? 'warning' : 'info'} sx={{ mb: 2 }}>
          {statusMessage}
        </Alert>
      )}

      {(!ingressPathsHealthy || !destHealthy) && (
        <Alert severity="warning" icon={<HealthAndSafety />} sx={{ mb: 2 }}>
          {!ingressPathsHealthy && 'One or more ingress paths are not accessible. '}
          {!destHealthy && 'The library folder cannot be reached, so files cannot be filed.'}
        </Alert>
      )}

      {(() => {
        // Starting the watcher would not help here: the server does not run the processor at all.
        if (backlog > 0 && queueStatus?.processing?.reason === 'auto_process_disabled') {
          return (
            <Alert severity="warning" sx={{ mb: 2 }}>
              <strong>{backlog} file{backlog !== 1 ? 's' : ''} waiting</strong>, and automatic matching is
              turned off on the server. Files are matched and filed only when you act on them here.
            </Alert>
          );
        }
        if (backlog > 0 && !watcher?.is_running) {
          return (
            <Alert severity="warning" sx={{ mb: 2 }}>
              <strong>{backlog} file{backlog !== 1 ? 's' : ''} waiting</strong>
              {needsReview > 0 && ` (${needsReview} need your review)`}, and the watcher is stopped.{' '}
              <Link href="/settings?tab=ingest">Start it in Settings</Link> to resume processing.
            </Alert>
          );
        }
        if (backlog > 0 && watcher?.is_running) {
          return (
            <Alert severity="info" sx={{ mb: 2 }}>
              {pending > 0 && <><strong>{pending}</strong> file{pending !== 1 ? 's' : ''} pending processing. </>}
              {needsReview > 0 && <><strong>{needsReview}</strong> file{needsReview !== 1 ? 's' : ''} need manual review.</>}
            </Alert>
          );
        }
        return null;
      })()}

    </>
  );
};

export default IngressStatusAlerts;
