'use client';

import React from 'react';
import Link from 'next/link';
import {
  Box,
  Checkbox,
  FormControlLabel,
  Link as MuiLink,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Typography,
} from '@mui/material';
import { ArrowForward } from '@mui/icons-material';

import FileTechChips from '@/components/ui/FileTechChips';
import StatusChip from '@/components/ui/StatusChip';
import { focusedCardSx, focusedRowSx } from '@/components/ui/focusedRow';
import usePhoneLayout from '@/hooks/shell/usePhoneLayout';
import { itemActions, itemTitleTab, SEVERITY_META, titleHref, type AttentionAction } from '@/service/attention/attentionModel';
import { borders, fontFamilies, surfaces } from '@/theme/tokens';
import type { AttentionItem } from '@/types/attention/Attention.type';
import { formatBytes } from '@/utils/format';
import TodoRowActions, { type DismissChoice } from './TodoRowActions';

interface Props {
  items: AttentionItem[];
  /** Label for the table (the kind's name). */
  label: string;
  /** Rows that can be bulk-selected (rename). Omit for no selection column. */
  selectable?: (item: AttentionItem) => boolean;
  selected?: Set<string>;
  onToggle?: (itemId: string) => void;
  onToggleAll?: (itemIds: string[], select: boolean) => void;
  busy?: boolean;
  onAction: (item: AttentionItem, action: AttentionAction) => void;
  onDismiss: (item: AttentionItem, choice: DismissChoice) => void;
  /** The row the keyboard shortcuts act on (index into `items`). */
  focusedIndex?: number;
  onFocusRow?: (index: number) => void;
}

const mono = { fontFamily: fontFamilies.mono, fontSize: '0.75rem', overflowWrap: 'anywhere' } as const;

/** current → expected, when the item has them. */
const CurrentExpected = ({ current, expected }: { current: string | null; expected: string | null }) => {
  if (!current && !expected) return null;
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap', mt: 0.5 }} aria-label="Current and expected name">
      {current && <Box component="span" sx={{ ...mono, color: 'text.secondary' }}>{current}</Box>}
      {current && expected && <ArrowForward sx={{ fontSize: 14, color: 'text.disabled' }} aria-label="should be" />}
      {expected && <Box component="span" sx={mono}>{expected}</Box>}
    </Box>
  );
};

type RowProps = Omit<Props, 'items' | 'label' | 'onToggleAll' | 'selectable' | 'focusedIndex' | 'onFocusRow'> & {
  item: AttentionItem;
  selectable: boolean;
  focused: boolean;
  onFocusRow?: () => void;
};

const TodoItemRow = ({ item, selectable, selected, onToggle, busy, onAction, onDismiss, focused, onFocusRow }: RowProps) => {
  const actions = itemActions(item);
  const severity = SEVERITY_META[item.severity] ?? SEVERITY_META.low;
  const href = titleHref(item, itemTitleTab(item));
  const file = item.file;

  return (
    <TableRow
      hover
      selected={selected?.has(item.id)}
      data-item-id={item.id}
      data-focused={focused ? 'true' : undefined}
      aria-current={focused ? 'true' : undefined}
      onClick={onFocusRow}
      sx={focusedRowSx(focused)}
    >
      {onToggle && (
        <TableCell padding="checkbox">
          {selectable && (
            <Checkbox
              size="small"
              checked={selected?.has(item.id) ?? false}
              onChange={() => onToggle(item.id)}
              slotProps={{ input: { 'aria-label': `Select ${item.title}` } }}
            />
          )}
        </TableCell>
      )}
      <TableCell component="th" scope="row" sx={{ minWidth: 280 }}>
        <Typography variant="body2" sx={{ fontWeight: 500, overflowWrap: 'anywhere' }}>{item.title}</Typography>
        <Typography variant="body2" color="text.secondary">{item.detail}</Typography>
        <CurrentExpected current={item.current} expected={item.expected} />
        {file && (
          <Stack direction="row" spacing={1} alignItems="center" useFlexGap flexWrap="wrap" sx={{ mt: 0.75 }}>
            {file.fileSize !== null && file.fileSize !== undefined && (
              <Typography variant="caption" color="text.secondary" sx={{ fontFamily: fontFamilies.mono }}>
                {formatBytes(file.fileSize, { precision: 'video' })}
              </Typography>
            )}
            <FileTechChips {...file} />
          </Stack>
        )}
        {actions.note && (
          <Typography variant="caption" color="text.secondary" component="p" sx={{ mt: 0.5 }}>{actions.note}</Typography>
        )}
      </TableCell>
      <TableCell sx={{ minWidth: 140 }}>
        {href ? (
          <MuiLink component={Link} href={href} variant="body2" underline="hover">{item.mediaTitle || 'Open title'}</MuiLink>
        ) : (
          <Typography variant="body2" color="text.disabled">{item.mediaTitle || 'No title yet'}</Typography>
        )}
      </TableCell>
      <TableCell>
        <StatusChip status={item.severity} tone={severity.tone} label={severity.label} />
      </TableCell>
      <TableCell align="right">
        <TodoRowActions item={item} actions={actions} busy={busy} onAction={onAction} onDismiss={onDismiss} />
      </TableCell>
    </TableRow>
  );
};

/** One item as a card (phone width): the item first, then its title and severity, then the actions. */
const TodoItemCard = ({ item, selectable, selected, onToggle, busy, onAction, onDismiss, focused, onFocusRow }: RowProps) => {
  const actions = itemActions(item);
  const severity = SEVERITY_META[item.severity] ?? SEVERITY_META.low;
  const href = titleHref(item, itemTitleTab(item));
  const file = item.file;
  const isSelected = selected?.has(item.id) ?? false;

  return (
    <Box
      component="li"
      data-item-id={item.id}
      data-focused={focused ? 'true' : undefined}
      aria-current={focused ? 'true' : undefined}
      aria-selected={onToggle && selectable ? isSelected : undefined}
      onClick={onFocusRow}
      sx={{
        listStyle: 'none',
        p: 1.5,
        borderBottom: `1px solid ${borders.default}`,
        '&:last-of-type': { borderBottom: 'none' },
        bgcolor: isSelected ? 'action.selected' : undefined,
        ...focusedCardSx(focused),
      }}
    >
      <Stack direction="row" spacing={1} alignItems="flex-start">
        {onToggle && selectable && (
          <Checkbox
            size="small"
            checked={isSelected}
            onChange={() => onToggle(item.id)}
            sx={{ p: 0.5, ml: -0.5 }}
            slotProps={{ input: { 'aria-label': `Select ${item.title}` } }}
          />
        )}
        <Box sx={{ minWidth: 0, flex: 1 }}>
          <Typography variant="body2" sx={{ fontWeight: 500, overflowWrap: 'anywhere' }}>{item.title}</Typography>
          <Typography variant="body2" color="text.secondary" sx={{ overflowWrap: 'anywhere' }}>{item.detail}</Typography>
          <CurrentExpected current={item.current} expected={item.expected} />
          {file && (
            <Stack direction="row" spacing={1} alignItems="center" useFlexGap flexWrap="wrap" sx={{ mt: 0.75 }}>
              {file.fileSize !== null && file.fileSize !== undefined && (
                <Typography variant="caption" color="text.secondary" sx={{ fontFamily: fontFamilies.mono }}>
                  {formatBytes(file.fileSize, { precision: 'video' })}
                </Typography>
              )}
              <FileTechChips {...file} />
            </Stack>
          )}
          {actions.note && (
            <Typography variant="caption" color="text.secondary" component="p" sx={{ mt: 0.5 }}>{actions.note}</Typography>
          )}
          <Stack direction="row" spacing={1} alignItems="center" useFlexGap flexWrap="wrap" sx={{ mt: 1 }}>
            <StatusChip status={item.severity} tone={severity.tone} label={severity.label} />
            {href ? (
              <MuiLink component={Link} href={href} variant="body2" underline="hover" sx={{ overflowWrap: 'anywhere' }}>{item.mediaTitle || 'Open title'}</MuiLink>
            ) : (
              <Typography variant="body2" color="text.disabled">{item.mediaTitle || 'No title yet'}</Typography>
            )}
          </Stack>
          <Box sx={{ mt: 1, display: 'flex', justifyContent: 'flex-start' }}>
            <TodoRowActions item={item} actions={actions} busy={busy} onAction={onAction} onDismiss={onDismiss} />
          </Box>
        </Box>
      </Stack>
    </Box>
  );
};

/** A dense table of one kind's items: what is wrong, the title it belongs to, severity, and the fix. Cards under 600 px. */
const TodoItemTable = ({ items, label, selectable, selected, onToggle, onToggleAll, busy, onAction, onDismiss, focusedIndex = -1, onFocusRow }: Props) => {
  const phone = usePhoneLayout();
  const selectableIds = selectable ? items.filter(selectable).map((item) => item.id) : [];
  const selectedCount = selectableIds.filter((id) => selected?.has(id)).length;
  const withSelection = Boolean(selectable && onToggle && selectableIds.length > 0);

  if (phone) {
    return (
      <Box sx={{ border: `1px solid ${borders.default}`, borderRadius: 1, bgcolor: surfaces.paper }}>
        {withSelection && (
          <Box sx={{ px: 1, py: 0.5, borderBottom: `1px solid ${borders.default}` }}>
            <FormControlLabel
              control={(
                <Checkbox
                  size="small"
                  checked={selectedCount > 0 && selectedCount === selectableIds.length}
                  indeterminate={selectedCount > 0 && selectedCount < selectableIds.length}
                  onChange={(event) => onToggleAll?.(selectableIds, event.target.checked)}
                  slotProps={{ input: { 'aria-label': 'Select all files' } }}
                />
              )}
              label={<Typography variant="body2">Select all</Typography>}
            />
          </Box>
        )}
        <Box component="ul" aria-label={label} sx={{ m: 0, p: 0 }}>
          {items.map((item, index) => (
            <TodoItemCard
              key={item.id}
              item={item}
              focused={index === focusedIndex}
              onFocusRow={onFocusRow ? () => onFocusRow(index) : undefined}
              selectable={Boolean(selectable?.(item))}
              selected={selected}
              onToggle={withSelection ? onToggle : undefined}
              busy={busy}
              onAction={onAction}
              onDismiss={onDismiss}
            />
          ))}
        </Box>
      </Box>
    );
  }

  return (
    <TableContainer sx={{ border: `1px solid ${borders.default}`, borderRadius: 1, bgcolor: surfaces.paper }}>
      <Table size="small" aria-label={label}>
        <TableHead>
          <TableRow>
            {withSelection && (
              <TableCell padding="checkbox">
                <Checkbox
                  size="small"
                  checked={selectedCount > 0 && selectedCount === selectableIds.length}
                  indeterminate={selectedCount > 0 && selectedCount < selectableIds.length}
                  onChange={(event) => onToggleAll?.(selectableIds, event.target.checked)}
                  slotProps={{ input: { 'aria-label': 'Select all files' } }}
                />
              </TableCell>
            )}
            <TableCell sx={{ color: 'text.secondary' }}>Item</TableCell>
            <TableCell sx={{ color: 'text.secondary' }}>Title</TableCell>
            <TableCell sx={{ color: 'text.secondary' }}>Severity</TableCell>
            <TableCell align="right" sx={{ color: 'text.secondary' }}>Actions</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {items.map((item, index) => (
            <TodoItemRow
              key={item.id}
              item={item}
              focused={index === focusedIndex}
              onFocusRow={onFocusRow ? () => onFocusRow(index) : undefined}
              selectable={Boolean(selectable?.(item))}
              selected={selected}
              onToggle={withSelection ? onToggle : undefined}
              busy={busy}
              onAction={onAction}
              onDismiss={onDismiss}
            />
          ))}
        </TableBody>
      </Table>
    </TableContainer>
  );
};

export default TodoItemTable;
