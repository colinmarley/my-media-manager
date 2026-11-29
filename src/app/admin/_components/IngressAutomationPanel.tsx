"use client";

import React from 'react';
import { Box, CircularProgress, Grid } from '@mui/material';
import ConfirmDialog from '@/components/ui/ConfirmDialog';
import IngressStatusAlerts from './ingress/IngressStatusAlerts';
import IngressStatusStrip from './ingress/IngressStatusStrip';
import IngressQueueCard from './ingress/IngressQueueCard';
import IngressHistoryCard from './ingress/IngressHistoryCard';
import IngressManualAssignDialog from './ingress/IngressManualAssignDialog';
import useIngressAssignDialog from '@/hooks/ingress/useIngressAssignDialog';
import useIngressBulkConfirm from '@/hooks/ingress/useIngressBulkConfirm';
import { bulkConfirmCopy } from '@/service/ingress/ingressQueueModel';
import useIngressQueueActions from '@/hooks/ingress/useIngressQueueActions';
import useIngressQueueSelection from '@/hooks/ingress/useIngressQueueSelection';
import useIngressStatus from '@/hooks/ingress/useIngressStatus';

/**
 * The Inbox as one flat list: a line of status, the files, then recent activity.
 *
 * State lives in the ingress hooks; each visual block is rendered by a section component
 * under `./ingress`. Starting and stopping the watcher and the automation settings live in
 * Settings > Ingest.
 */

const IngressAutomationPanel: React.FC = () => {
  const status = useIngressStatus();
  const selection = useIngressQueueSelection({
    queueItems: status.queueItems,
    filteredQueueItems: status.filteredQueueItems,
    selectedQueueItemIds: status.selectedQueueItemIds,
    setSelectedQueueItemIds: status.setSelectedQueueItemIds,
    lastSelectedQueueItemId: status.lastSelectedQueueItemId,
    setLastSelectedQueueItemId: status.setLastSelectedQueueItemId,
  });
  const queueActions = useIngressQueueActions({
    queueItems: status.queueItems,
    selectedQueueItems: selection.selectedQueueItems,
    refreshAll: status.refreshAll,
    setError: status.setError,
    setWorking: status.setWorking,
  });
  const bulkConfirm = useIngressBulkConfirm({
    onAccept: queueActions.handleBulkAccept,
    onDismiss: queueActions.handleBulkReject,
  });
  const assignDialog = useIngressAssignDialog({
    queueItems: status.queueItems,
    refreshAll: status.refreshAll,
    setError: status.setError,
    setSelectedQueueItemIds: status.setSelectedQueueItemIds,
  });

  if (status.loading) {
    return (
      <Box sx={{ display: 'flex', justifyContent: 'center', py: 6 }}>
        <CircularProgress />
      </Box>
    );
  }

  return (
    <Box>
      <IngressStatusAlerts
        error={status.error}
        statusMessage={status.statusMessage}
        watcher={status.watcher}
        queueStatus={status.queueStatus}
        health={status.health}
      />

      <IngressStatusStrip
        watcher={status.watcher}
        queueStatus={status.queueStatus}
        health={status.health}
        working={status.working}
        onRefresh={status.refreshAll}
      />

      <Grid container spacing={2}>
        <Grid size={{ xs: 12 }}>
          <IngressQueueCard
            working={status.working}
            selectedQueueItemIds={status.selectedQueueItemIds}
            selectableVisibleItems={selection.selectableVisibleItems}
            selectedVisibleCount={selection.selectedVisibleCount}
            selectedAcceptCount={selection.selectedAcceptCount}
            selectedRejectCount={selection.selectedRejectCount}
            selectedRetryCount={selection.selectedRetryCount}
            visibleQueueItems={selection.visibleQueueItems}
            filteredQueueItemsCount={status.filteredQueueItems.length}
            queuePage={selection.queuePage}
            queueRowsPerPage={selection.queueRowsPerPage}
            setQueuePage={selection.setQueuePage}
            setQueueRowsPerPage={selection.setQueueRowsPerPage}
            onToggleSelectAllVisible={selection.toggleSelectAllVisible}
            onBulkAccept={() => bulkConfirm.ask('accept')}
            onBulkReject={() => bulkConfirm.ask('dismiss')}
            onBulkRetry={queueActions.handleBulkRetry}
            onOpenAssignDialog={assignDialog.openAssignDialog}
            onReclassify={queueActions.handleUpdateClassification}
            onRetry={queueActions.handleRetry}
            onMarkDone={queueActions.handleMarkDone}
            onMarkFailed={queueActions.handleMarkFailed}
            onResetToEncoded={queueActions.handleResetToEncoded}
            onToggleItemSelection={selection.toggleQueueItemSelection}
          />
        </Grid>

        <Grid size={{ xs: 12 }}>
          <IngressHistoryCard history={status.history} />
        </Grid>
      </Grid>

      <IngressManualAssignDialog
        open={assignDialog.assignDialogOpen}
        assigning={assignDialog.assigning}
        assignSearching={assignDialog.assignSearching}
        assignTargetCount={assignDialog.assignTargetItemIds.length}
        assignMediaType={assignDialog.assignMediaType}
        onAssignMediaTypeChange={assignDialog.setAssignMediaType}
        assignSearchMode={assignDialog.assignSearchMode}
        onAssignSearchModeChange={assignDialog.handleAssignSearchModeChange}
        assignSearchSource={assignDialog.assignSearchSource}
        onAssignSearchSourceChange={assignDialog.handleAssignSearchSourceChange}
        assignSearchQuery={assignDialog.assignSearchQuery}
        onAssignSearchQueryChange={assignDialog.setAssignSearchQuery}
        assignImdbQuery={assignDialog.assignImdbQuery}
        onAssignImdbQueryChange={assignDialog.setAssignImdbQuery}
        assignSearchResults={assignDialog.assignSearchResults}
        visibleAssignSearchResults={assignDialog.visibleAssignSearchResults}
        selectedAssignResult={assignDialog.selectedAssignResult}
        onSelectAssignResult={assignDialog.setSelectedAssignResult}
        assignTargets={assignDialog.assignTargets}
        episodeMapByItemId={assignDialog.episodeMapByItemId}
        onEpisodeMappingChange={assignDialog.updateEpisodeMapping}
        organizeAfterAssign={assignDialog.organizeAfterAssign}
        onOrganizeAfterAssignChange={assignDialog.setOrganizeAfterAssign}
        onSearch={assignDialog.handleAssignSearch}
        onImdbSearch={assignDialog.handleAssignImdbSearch}
        onResultsScroll={assignDialog.handleAssignResultsScroll}
        onClose={assignDialog.closeAssignDialog}
        onAssign={assignDialog.handleManualAssign}
      />

      {bulkConfirm.confirming && (
        <ConfirmDialog
          open
          {...bulkConfirmCopy(
            bulkConfirm.confirming,
            bulkConfirm.confirming === 'accept' ? selection.selectedAcceptCount : selection.selectedRejectCount,
          )}
          busy={status.working}
          onClose={bulkConfirm.cancel}
          onConfirm={bulkConfirm.confirm}
        />
      )}
    </Box>
  );
};

export default IngressAutomationPanel;
