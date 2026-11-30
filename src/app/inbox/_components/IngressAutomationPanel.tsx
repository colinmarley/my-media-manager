"use client";

import React from 'react';
import { Box, CircularProgress, Grid } from '@mui/material';
import ConfirmDialog from '@/components/ui/ConfirmDialog';
import IngressStatusAlerts from './ingress/IngressStatusAlerts';
import IngressStatusStrip from './ingress/IngressStatusStrip';
import IngressQueueCard from './ingress/IngressQueueCard';
import IngressQueueFilters from './ingress/IngressQueueFilters';
import IngressHistoryCard from './ingress/IngressHistoryCard';
import IngressManualAssignDialog from './ingress/IngressManualAssignDialog';
import useIngressAssignDialog from '@/hooks/ingress/useIngressAssignDialog';
import useIngressBulkConfirm from '@/hooks/ingress/useIngressBulkConfirm';
import { bulkConfirmCopy } from '@/service/ingress/ingressQueueModel';
import useIngressQueueActions from '@/hooks/ingress/useIngressQueueActions';
import useIngressQueueFilters from '@/hooks/ingress/useIngressQueueFilters';
import useIngressQueueSelection from '@/hooks/ingress/useIngressQueueSelection';
import useIngressQueueShortcuts from '@/hooks/ingress/useIngressQueueShortcuts';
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
  const filters = useIngressQueueFilters(status.filteredQueueItems);
  const selection = useIngressQueueSelection({
    queueItems: status.queueItems,
    filteredQueueItems: filters.listedItems,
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
  const shortcuts = useIngressQueueShortcuts({
    rows: selection.visibleQueueItems,
    listedCount: filters.listedItems.length,
    page: selection.queuePage,
    rowsPerPage: selection.queueRowsPerPage,
    setPage: selection.setQueuePage,
    busy: status.working || assignDialog.assignDialogOpen || Boolean(bulkConfirm.confirming),
    enabled: !status.loading,
    onAccept: (itemId) => void queueActions.handleMarkDone(itemId),
    onDismiss: (itemId) => void queueActions.handleMarkFailed(itemId),
    onAssign: assignDialog.openAssignDialog,
    onRetry: (itemId) => void queueActions.handleRetry(itemId),
    onToggleSelection: selection.toggleQueueItemSelection,
    resetOn: [filters.statusFilter, filters.searchQuery],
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
        <Grid size={{ xs: 12 }} ref={shortcuts.listRef}>
          <IngressQueueCard
            toolbar={(
              <IngressQueueFilters
                filters={filters}
                helpOpen={shortcuts.helpOpen}
                onOpenHelp={() => shortcuts.setHelpOpen(true)}
                onCloseHelp={() => shortcuts.setHelpOpen(false)}
              />
            )}
            emptyMessage={filters.filtersActive && filters.openCount > 0 ? 'No files match these filters.' : undefined}
            focusedIndex={shortcuts.focusedIndex}
            onFocusRow={shortcuts.setFocusedIndex}
            working={status.working}
            selectedQueueItemIds={status.selectedQueueItemIds}
            selectableVisibleItems={selection.selectableVisibleItems}
            selectedVisibleCount={selection.selectedVisibleCount}
            selectedAcceptCount={selection.selectedAcceptCount}
            selectedRejectCount={selection.selectedRejectCount}
            selectedRetryCount={selection.selectedRetryCount}
            visibleQueueItems={selection.visibleQueueItems}
            filteredQueueItemsCount={filters.listedItems.length}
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
