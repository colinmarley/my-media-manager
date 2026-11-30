'use client';

/**
 * Discs & Tapes at phone width (under 600 px): each row of the tables as a card, title first,
 * then the key facts and the same actions. Sorting moves from the column headers into a
 * "Sort by" menu; paging stays under the list.
 */
import React from 'react';
import Link from 'next/link';
import {
  Box, Chip, FormControl, IconButton, InputLabel, MenuItem, Paper, Select, Stack, Tooltip, Typography,
} from '@mui/material';
import ArrowDownwardIcon from '@mui/icons-material/ArrowDownward';
import ArrowUpwardIcon from '@mui/icons-material/ArrowUpward';
import EditIcon from '@mui/icons-material/Edit';
import DeleteIcon from '@mui/icons-material/Delete';
import PlaylistAddIcon from '@mui/icons-material/PlaylistAdd';
import PlaylistRemoveIcon from '@mui/icons-material/PlaylistRemove';
import { CatalogDisc } from '@/types/catalog/Disc.type';
import { CatalogTape } from '@/types/catalog/Tape.type';
import { formatStorageLocation } from '@/utils/storageLocation';
import { borders } from '@/theme/tokens';
import LoanChip from './LoanChip';

export function PhoneSortBar<K extends string>({ options, sortKey, direction, onSort }: {
  options: Array<{ key: K; label: string }>;
  sortKey: K;
  direction: 'asc' | 'desc';
  /** Same as clicking a column header: the sorted column again flips the direction. */
  onSort: (key: K) => void;
}) {
  return (
    <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 1 }}>
      <FormControl size="small" sx={{ minWidth: 160, flex: 1 }}>
        <InputLabel id="phone-sort-label">Sort by</InputLabel>
        <Select
          labelId="phone-sort-label" label="Sort by" value={sortKey}
          onChange={(e) => { if (e.target.value !== sortKey) onSort(e.target.value as K); }}
        >
          {options.map((o) => <MenuItem key={o.key} value={o.key}>{o.label}</MenuItem>)}
        </Select>
      </FormControl>
      <Tooltip title={direction === 'asc' ? 'Ascending' : 'Descending'}>
        <IconButton
          aria-label={direction === 'asc' ? 'Sorted ascending, sort descending' : 'Sorted descending, sort ascending'}
          onClick={() => onSort(sortKey)}
        >
          {direction === 'asc' ? <ArrowUpwardIcon /> : <ArrowDownwardIcon />}
        </IconButton>
      </Tooltip>
    </Stack>
  );
}

const cardSx = {
  listStyle: 'none',
  p: 1.5,
  borderBottom: `1px solid ${borders.default}`,
  '&:last-of-type': { borderBottom: 'none' },
} as const;

/** "Rip next" add / remove, shared by the table rows and the cards. */
export function RipNextButton({ disc, busy, onToggle }: {
  disc: CatalogDisc; busy?: boolean; onToggle: (disc: CatalogDisc) => void;
}) {
  const queued = Boolean(disc.ripQueuedAt);
  const label = queued ? 'Remove from Rip next' : 'Add to Rip next';
  return (
    <Tooltip title={label}>
      <span>
        <IconButton size="small" aria-label={`${label}: ${disc.title}`} disabled={busy} onClick={() => onToggle(disc)}>
          {queued ? <PlaylistRemoveIcon fontSize="small" /> : <PlaylistAddIcon fontSize="small" />}
        </IconButton>
      </span>
    </Tooltip>
  );
}

const Fact = ({ label, value }: { label: string; value?: string | null }) => (
  <Typography variant="caption" color="text.secondary" component="span">
    {label}: <Box component="span" sx={{ color: 'text.primary' }}>{value || '—'}</Box>
  </Typography>
);

export function DiscCards({ discs, ripBusyId, onEdit, onDelete, onToggleRipNext, onReturned }: {
  discs: CatalogDisc[];
  ripBusyId?: string | null;
  onEdit: (disc: CatalogDisc) => void;
  onDelete: (disc: CatalogDisc) => void;
  onToggleRipNext: (disc: CatalogDisc) => void;
  onReturned: () => void;
}) {
  return (
    <Paper variant="outlined">
      <Box component="ul" aria-label="Discs" sx={{ m: 0, p: 0 }}>
        {discs.map((disc) => (
          <Box component="li" key={disc.id} sx={cardSx}>
            <Typography variant="body2" sx={{ fontWeight: 500, overflowWrap: 'anywhere' }}>
              <Link href={`/discs/discs/${disc.id}`}>{disc.title}</Link>
            </Typography>
            <Stack direction="row" useFlexGap flexWrap="wrap" columnGap={1.5} rowGap={0.25} sx={{ mt: 0.5 }}>
              <Fact label="Format" value={disc.format} />
              <Fact label="Location" value={formatStorageLocation(disc)} />
              {disc.condition && <Fact label="Condition" value={disc.condition} />}
              {disc.regionCode && <Fact label="Region" value={disc.regionCode} />}
            </Stack>
            <Stack direction="row" alignItems="center" useFlexGap flexWrap="wrap" spacing={0.5} sx={{ mt: 0.75 }}>
              {!disc.linkedFileCount && <Chip label="Unripped" size="small" color="warning" variant="outlined" />}
              {disc.ripQueuedAt && <Chip label="Rip next" size="small" color="primary" variant="outlined" />}
              {disc.containsSpecialFeatures && <Chip label="has extras" size="small" color="info" variant="outlined" />}
              <LoanChip item={disc} kind="discs" onReturned={onReturned} />
              <Box sx={{ ml: 'auto', display: 'flex' }}>
                <RipNextButton disc={disc} busy={ripBusyId === disc.id} onToggle={onToggleRipNext} />
                <Tooltip title="Edit">
                  <IconButton size="small" aria-label={`Edit ${disc.title}`} onClick={() => onEdit(disc)}>
                    <EditIcon fontSize="small" />
                  </IconButton>
                </Tooltip>
                <Tooltip title="Delete">
                  <IconButton size="small" color="error" aria-label={`Delete ${disc.title}`} onClick={() => onDelete(disc)}>
                    <DeleteIcon fontSize="small" />
                  </IconButton>
                </Tooltip>
              </Box>
            </Stack>
          </Box>
        ))}
      </Box>
    </Paper>
  );
}

export function TapeCards({ tapes, onEdit, onDelete, onReturned }: {
  tapes: CatalogTape[];
  onEdit: (tape: CatalogTape) => void;
  onDelete: (tape: CatalogTape) => void;
  onReturned: () => void;
}) {
  return (
    <Paper variant="outlined">
      <Box component="ul" aria-label="Tapes" sx={{ m: 0, p: 0 }}>
        {tapes.map((tape) => (
          <Box component="li" key={tape.id} sx={cardSx}>
            <Typography variant="body2" sx={{ fontWeight: 500, overflowWrap: 'anywhere' }}>
              <Link href={`/discs/tapes/${tape.id}`}>{tape.title}</Link>
            </Typography>
            <Stack direction="row" useFlexGap flexWrap="wrap" columnGap={1.5} rowGap={0.25} sx={{ mt: 0.5 }}>
              <Fact label="Type" value={tape.tapeType ? tape.tapeType.toUpperCase() : null} />
              <Fact label="Label" value={tape.tapeLabel} />
              <Fact label="Location" value={formatStorageLocation(tape)} />
              {tape.brand && <Fact label="Brand" value={tape.brand} />}
              {tape.condition && <Fact label="Condition" value={tape.condition} />}
            </Stack>
            <Stack direction="row" alignItems="center" useFlexGap flexWrap="wrap" spacing={0.5} sx={{ mt: 0.75 }}>
              {!tape.linkedFileCount && <Chip label="Unripped" size="small" color="warning" variant="outlined" />}
              <LoanChip item={tape} kind="tapes" onReturned={onReturned} />
              <Box sx={{ ml: 'auto', display: 'flex' }}>
                <Tooltip title="Edit">
                  <IconButton size="small" aria-label={`Edit ${tape.title}`} onClick={() => onEdit(tape)}>
                    <EditIcon fontSize="small" />
                  </IconButton>
                </Tooltip>
                <Tooltip title="Delete">
                  <IconButton size="small" color="error" aria-label={`Delete ${tape.title}`} onClick={() => onDelete(tape)}>
                    <DeleteIcon fontSize="small" />
                  </IconButton>
                </Tooltip>
              </Box>
            </Stack>
          </Box>
        ))}
      </Box>
    </Paper>
  );
}
