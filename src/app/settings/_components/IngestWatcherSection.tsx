'use client';

import React from 'react';
import { Alert, Box, CircularProgress, Typography } from '@mui/material';
import { FolderPickerDialog } from '@/components/files/FolderPicker';
import IngressWatcherControlCard from '@/app/inbox/_components/ingress/IngressWatcherControlCard';
import StatusChip from '@/components/ui/StatusChip';
import { processingPausedLabel, watcherLabel } from '@/app/inbox/_components/ingress/IngressStatusStrip';
import useIngressStatus from '@/hooks/ingress/useIngressStatus';
import useIngressWatcherControl from '@/hooks/ingress/useIngressWatcherControl';

/**
 * Start and stop the folder watcher, and queue what is already in the ingest folder.
 * This used to sit above the file list on the Inbox page.
 */
export default function IngestWatcherSection() {
  const status = useIngressStatus();
  const watcherControl = useIngressWatcherControl({
    parsePathsInput: status.parsePathsInput,
    refreshAll: status.refreshAll,
    setError: status.setError,
    setStatusMessage: status.setStatusMessage,
    setWorking: status.setWorking,
  });

  const paused = processingPausedLabel(status.queueStatus?.processing);

  if (status.loading) {
    return <Box sx={{ py: 3, textAlign: 'center' }}><CircularProgress size={24} /></Box>;
  }

  return (
    <Box sx={{ mb: 3 }}>
      {status.error && <Alert severity="error" sx={{ mb: 2 }}>{status.error}</Alert>}
      {status.statusMessage && <Alert severity="info" sx={{ mb: 2 }}>{status.statusMessage}</Alert>}
      <Box sx={{ mb: 1, display: 'flex', gap: 1, flexWrap: 'wrap' }}>
        <StatusChip status={status.watcher?.is_running ? 'running' : 'stopped'} label={watcherLabel(status.watcher)} />
        {paused && <StatusChip status="stopped" label={paused} />}
      </Box>
      <Typography variant="caption" color="text.secondary" component="p" sx={{ mb: 1 }}>
        Stopping the watcher also pauses automatic matching and filing of the files already in the Inbox.
        Start or stop is remembered when the server restarts.
      </Typography>
      <IngressWatcherControlCard
        pathsInput={status.pathsInput}
        onPathsInputChange={status.setPathsInput}
        processExistingOnStart={watcherControl.processExistingOnStart}
        onProcessExistingOnStartChange={watcherControl.setProcessExistingOnStart}
        working={status.working}
        watcher={status.watcher}
        onOpenFolderBrowser={() => watcherControl.setFolderBrowserOpen(true)}
        onStartWatcher={watcherControl.handleStartWatcher}
        onStopWatcher={watcherControl.handleStopWatcher}
        onProcessPending={watcherControl.handleProcessPending}
        onRefresh={status.refreshAll}
      />
      <FolderPickerDialog
        title="Add an ingest folder"
        selectLabel="Add This Folder"
        open={watcherControl.folderBrowserOpen}
        onClose={() => watcherControl.setFolderBrowserOpen(false)}
        onSelect={(path) => {
          status.handleAddIngressPath(path);
          watcherControl.setFolderBrowserOpen(false);
        }}
      />
    </Box>
  );
}
