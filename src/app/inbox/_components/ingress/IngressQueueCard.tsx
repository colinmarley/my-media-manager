'use client';

import React from 'react';
import {
  Box,
  Button,
  Card,
  CardContent,
  Checkbox,
  FormControlLabel,
  Paper,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TablePagination,
  TableRow,
  Typography,
} from '@mui/material';
import type {
  IngressQueueItem,
  QueueClassificationOverride,
} from '@/service/ingress/IngressAutomationService';
import { QUEUE_ROWS_PER_PAGE_OPTIONS } from '@/service/ingress/ingressQueueModel';
import IngressQueueTableRow from './IngressQueueTableRow';
import IngressQueueItemCard from './IngressQueueItemCard';
import usePhoneLayout from '@/hooks/shell/usePhoneLayout';

/** Under 600 px the pagination toolbar wraps instead of pushing the page sideways. */
export const PHONE_PAGINATION_SX = {
  '& .MuiTablePagination-toolbar': { flexWrap: 'wrap', pl: { xs: 1, sm: 2 } },
  '& .MuiTablePagination-spacer': { display: { xs: 'none', sm: 'block' } },
} as const;

type Props = {
  working: boolean;
  selectedQueueItemIds: string[];
  selectableVisibleItems: IngressQueueItem[];
  selectedVisibleCount: number;
  selectedAcceptCount: number;
  selectedRejectCount: number;
  selectedRetryCount: number;
  visibleQueueItems: IngressQueueItem[];
  filteredQueueItemsCount: number;
  queuePage: number;
  queueRowsPerPage: number;
  setQueuePage: (page: number) => void;
  setQueueRowsPerPage: (rowsPerPage: number) => void;
  onToggleSelectAllVisible: () => void;
  onBulkAccept: () => void;
  onBulkReject: () => void;
  onBulkRetry: () => void;
  onOpenAssignDialog: (itemIds: string[]) => void;
  onReclassify: (itemIds: string[], classification: QueueClassificationOverride) => void;
  onRetry: (itemId: string) => void;
  onMarkDone: (itemId: string) => void;
  onMarkFailed: (itemId: string) => void;
  onToggleItemSelection: (itemId: string, shiftKey: boolean) => void;
  /** Filters and the shortcuts button, shown between the heading and the table. */
  toolbar?: React.ReactNode;
  /** Shown instead of the "no files are waiting" line when filters hide every file. */
  emptyMessage?: string;
  /** The row the keyboard shortcuts act on (index into `visibleQueueItems`). */
  focusedIndex?: number;
  onFocusRow?: (index: number) => void;
};

const IngressQueueCard: React.FC<Props> = ({
  working,
  selectedQueueItemIds,
  selectableVisibleItems,
  selectedVisibleCount,
  selectedAcceptCount,
  selectedRejectCount,
  selectedRetryCount,
  visibleQueueItems,
  filteredQueueItemsCount,
  queuePage,
  queueRowsPerPage,
  setQueuePage,
  setQueueRowsPerPage,
  onToggleSelectAllVisible,
  onBulkAccept,
  onBulkReject,
  onBulkRetry,
  onOpenAssignDialog,
  onReclassify,
  onRetry,
  onMarkDone,
  onMarkFailed,
  onToggleItemSelection,
  toolbar,
  emptyMessage,
  focusedIndex = -1,
  onFocusRow,
}) => {
  const phone = usePhoneLayout();
  return (
  <Card>
    <CardContent>
      <Box sx={{ display: 'flex', justifyContent: 'space-between', gap: 2, flexWrap: 'wrap', mb: 2 }}>
        <Typography variant="h6">Files</Typography>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
          <Typography variant="caption" color="text.secondary">
            {selectedQueueItemIds.length > 0
              ? `${selectedQueueItemIds.length} selected`
              : `${selectableVisibleItems.length} selectable`}
          </Typography>
          <Button
            size="small"
            variant="contained"
            onClick={onBulkAccept}
            disabled={working || selectedAcceptCount === 0}
          >
            Accept Selected
          </Button>
          <Button
            size="small"
            variant="text"
            onClick={() => onReclassify(selectedQueueItemIds, 'auto')}
            disabled={working || selectedQueueItemIds.length === 0}
          >
            Auto
          </Button>
          <Button
            size="small"
            variant="text"
            onClick={() => onReclassify(selectedQueueItemIds, 'main_feature')}
            disabled={working || selectedQueueItemIds.length === 0}
          >
            Mark as main feature
          </Button>
          <Button
            size="small"
            variant="text"
            color="warning"
            onClick={() => onReclassify(selectedQueueItemIds, 'special_feature')}
            disabled={working || selectedQueueItemIds.length === 0}
          >
            Mark as extra
          </Button>
          <Button
            size="small"
            variant="text"
            onClick={() => onReclassify(selectedQueueItemIds, 'alternate_version')}
            disabled={working || selectedQueueItemIds.length === 0}
          >
            Mark as another version
          </Button>
          <Button
            size="small"
            variant="outlined"
            color="error"
            onClick={onBulkReject}
            disabled={working || selectedRejectCount === 0}
          >
            Dismiss Selected
          </Button>
          <Button
            size="small"
            variant="outlined"
            onClick={onBulkRetry}
            disabled={working || selectedRetryCount === 0}
          >
            Retry Selected
          </Button>
          <Button
            size="small"
            variant="outlined"
            onClick={() => onOpenAssignDialog(selectedQueueItemIds)}
            disabled={working || selectedQueueItemIds.length === 0}
          >
            Assign Selected
          </Button>
        </Box>
      </Box>
      {toolbar}
      {phone ? (
        <Paper variant="outlined">
          <Box sx={{ px: 1, py: 0.5, borderBottom: 1, borderColor: 'divider' }}>
            <FormControlLabel
              control={(
                <Checkbox
                  size="small"
                  indeterminate={selectedVisibleCount > 0 && selectedVisibleCount < selectableVisibleItems.length}
                  checked={selectableVisibleItems.length > 0 && selectedVisibleCount === selectableVisibleItems.length}
                  disabled={selectableVisibleItems.length === 0}
                  onChange={onToggleSelectAllVisible}
                  inputProps={{ 'aria-label': 'Select all files' }}
                />
              )}
              label={<Typography variant="body2">Select all on this page</Typography>}
            />
          </Box>
          {visibleQueueItems.length === 0 ? (
            <Typography variant="body2" color="text.secondary" sx={{ p: 1.5 }}>
              {emptyMessage ?? 'No files are waiting. New files show up here when they land in the ingest folder.'}
            </Typography>
          ) : (
            <Box component="ul" aria-label="Files" sx={{ m: 0, p: 0 }}>
              {visibleQueueItems.map((item, index) => (
                <IngressQueueItemCard
                  key={item.id}
                  item={item}
                  focused={index === focusedIndex}
                  onFocusRow={onFocusRow ? () => onFocusRow(index) : undefined}
                  selected={selectedQueueItemIds.includes(item.id)}
                  working={working}
                  onToggleSelection={onToggleItemSelection}
                  onRetry={onRetry}
                  onAssign={onOpenAssignDialog}
                  onMarkDone={onMarkDone}
                  onMarkFailed={onMarkFailed}
                  onReclassify={onReclassify}
                />
              ))}
            </Box>
          )}
        </Paper>
      ) : (
      <TableContainer component={Paper} variant="outlined">
        <Table size="small">
          <TableHead>
            <TableRow>
              <TableCell padding="checkbox">
                <Checkbox
                  indeterminate={selectedVisibleCount > 0 && selectedVisibleCount < selectableVisibleItems.length}
                  checked={selectableVisibleItems.length > 0 && selectedVisibleCount === selectableVisibleItems.length}
                  disabled={selectableVisibleItems.length === 0}
                  onChange={onToggleSelectAllVisible}
                  inputProps={{ 'aria-label': 'Select all files' }}
                />
              </TableCell>
              <TableCell>File</TableCell>
              <TableCell>Duration</TableCell>
              <TableCell>Status</TableCell>
              <TableCell>Classification</TableCell>
              <TableCell>Match / Proposed Path</TableCell>
              <TableCell>Confidence</TableCell>
              <TableCell>Actions</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {visibleQueueItems.length === 0 ? (
              <TableRow>
                <TableCell colSpan={8} sx={{ color: 'text.secondary' }}>
                  {emptyMessage ?? 'No files are waiting. New files show up here when they land in the ingest folder.'}
                </TableCell>
              </TableRow>
            ) : (
              visibleQueueItems.map((item, index) => (
                <IngressQueueTableRow
                  key={item.id}
                  item={item}
                  focused={index === focusedIndex}
                  onFocusRow={onFocusRow ? () => onFocusRow(index) : undefined}
                  selected={selectedQueueItemIds.includes(item.id)}
                  working={working}
                  onToggleSelection={onToggleItemSelection}
                  onRetry={onRetry}
                  onAssign={onOpenAssignDialog}
                  onMarkDone={onMarkDone}
                  onMarkFailed={onMarkFailed}
                  onReclassify={onReclassify}
                />
              ))
            )}
          </TableBody>
        </Table>
      </TableContainer>
      )}
      <TablePagination
        component="div"
        count={filteredQueueItemsCount}
        page={queuePage}
        onPageChange={(_, newPage) => setQueuePage(newPage)}
        rowsPerPage={queueRowsPerPage}
        onRowsPerPageChange={(event) => {
          setQueueRowsPerPage(parseInt(event.target.value, 10));
          setQueuePage(0);
        }}
        rowsPerPageOptions={QUEUE_ROWS_PER_PAGE_OPTIONS}
        sx={PHONE_PAGINATION_SX}
      />
    </CardContent>
  </Card>
  );
};

export default IngressQueueCard;
