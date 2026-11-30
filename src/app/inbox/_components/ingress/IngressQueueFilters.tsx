'use client';

import React from 'react';
import {
  Box, FormControl, InputAdornment, InputLabel, MenuItem, Select, Stack, TextField, Typography,
} from '@mui/material';
import { SearchOutlined } from '@mui/icons-material';
import KeyboardShortcutsHelp from '@/components/ui/KeyboardShortcutsHelp';
import { resolveStatus } from '@/components/ui/StatusChip';
import type { IngressQueueFilters as Filters } from '@/hooks/ingress/useIngressQueueFilters';
import { INBOX_SHORTCUT_HELP } from '@/hooks/ingress/useIngressQueueShortcuts';
import { QUEUE_LIST_STATUS_FILTERS, type QueueListStatusFilter } from '@/service/ingress/ingressQueueModel';

type Props = {
  filters: Filters;
  helpOpen: boolean;
  onOpenHelp: () => void;
  onCloseHelp: () => void;
};

/** The flat list's status filter, search and keyboard shortcuts button. */
const IngressQueueFilters: React.FC<Props> = ({ filters, helpOpen, onOpenHelp, onCloseHelp }) => (
  <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1.5} alignItems={{ sm: 'center' }} sx={{ mb: 2 }}>
    <FormControl size="small" sx={{ minWidth: 180 }}>
      <InputLabel id="inbox-status-filter-label">Status</InputLabel>
      <Select
        labelId="inbox-status-filter-label"
        label="Status"
        value={filters.statusFilter}
        onChange={(event) => filters.setStatusFilter(event.target.value as QueueListStatusFilter)}
      >
        {QUEUE_LIST_STATUS_FILTERS.map((value) => (
          <MenuItem key={value} value={value}>
            {value === 'all'
              ? `All open (${filters.openCount.toLocaleString()})`
              : `${resolveStatus(value).label} (${(filters.statusCounts[value] ?? 0).toLocaleString()})`}
          </MenuItem>
        ))}
      </Select>
    </FormControl>
    <TextField
      size="small"
      label="Search file name or title"
      value={filters.searchInput}
      onChange={(event) => filters.setSearchInput(event.target.value)}
      sx={{ minWidth: { sm: 280 } }}
      slotProps={{
        input: {
          startAdornment: <InputAdornment position="start"><SearchOutlined fontSize="small" /></InputAdornment>,
        },
      }}
    />
    {filters.filtersActive && (
      <Typography variant="caption" color="text.secondary" data-testid="inbox-filter-count">
        {`${filters.listedItems.length.toLocaleString()} of ${filters.openCount.toLocaleString()} files`}
      </Typography>
    )}
    <Box sx={{ flexGrow: 1 }} />
    <KeyboardShortcutsHelp
      actions={INBOX_SHORTCUT_HELP}
      open={helpOpen}
      onOpen={onOpenHelp}
      onClose={onCloseHelp}
      note="Accept selected and Dismiss selected still ask first."
    />
  </Stack>
);

export default IngressQueueFilters;
