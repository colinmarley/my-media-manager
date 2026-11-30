'use client';

import React from 'react';
import {
  Box,
  Checkbox,
  Chip,
  FormControl,
  IconButton,
  InputLabel,
  MenuItem,
  Select,
  Stack,
  Tooltip,
  Typography,
} from '@mui/material';
import { Cancel, CheckCircle, Edit, Replay } from '@mui/icons-material';
import type {
  IngressQueueItem,
  QueueClassificationOverride,
} from '@/service/ingress/IngressAutomationService';
import {
  CLASSIFICATION_OPTIONS,
  formatDuration,
  getQueueClassificationBadges,
  getSourceFolderLabel,
  isAwaitingDestination,
  isClassificationEditable,
  isQueueItemSelectable,
} from '@/service/ingress/ingressQueueModel';
import { IngressConfidenceWithExplanation } from './IngressMatchExplanation';
import StatusChip from '@/components/ui/StatusChip';
import { focusedCardSx } from '@/components/ui/focusedRow';
import { borders } from '@/theme/tokens';

type Props = {
  item: IngressQueueItem;
  selected: boolean;
  working: boolean;
  onToggleSelection: (itemId: string, shiftKey: boolean) => void;
  onRetry: (itemId: string) => void;
  onAssign: (itemIds: string[]) => void;
  onMarkDone: (itemId: string) => void;
  onMarkFailed: (itemId: string) => void;
  onReclassify: (itemIds: string[], classification: QueueClassificationOverride) => void;
  focused?: boolean;
  onFocusRow?: () => void;
};

/** One Inbox file as a card (phone width): the same facts and actions as IngressQueueTableRow. */
const IngressQueueItemCard: React.FC<Props> = ({
  item,
  selected,
  working,
  onToggleSelection,
  onRetry,
  onAssign,
  onMarkDone,
  onMarkFailed,
  onReclassify,
  focused = false,
  onFocusRow,
}) => {
  const folder = getSourceFolderLabel(item);
  const match = item.best_match?.title;
  return (
    <Box
      component="li"
      data-focused={focused ? 'true' : undefined}
      aria-current={focused ? 'true' : undefined}
      onClick={onFocusRow}
      sx={{
        listStyle: 'none',
        p: 1.5,
        borderBottom: `1px solid ${borders.default}`,
        '&:last-of-type': { borderBottom: 'none' },
        bgcolor: selected ? 'action.selected' : undefined,
        ...focusedCardSx(focused),
      }}
    >
      <Stack direction="row" spacing={1} alignItems="flex-start">
        <Checkbox
          size="small"
          checked={selected}
          disabled={!isQueueItemSelectable(item) || working}
          onChange={(event) => onToggleSelection(item.id, event.nativeEvent instanceof MouseEvent ? event.nativeEvent.shiftKey : false)}
          inputProps={{ 'aria-label': `Select ${item.file_name}` }}
          sx={{ p: 0.5, ml: -0.5 }}
        />
        <Box sx={{ minWidth: 0, flex: 1 }}>
          <Typography variant="body2" sx={{ fontWeight: 500, overflowWrap: 'anywhere' }} title={item.file_path}>
            {item.file_name}
          </Typography>
          {folder && (
            <Typography variant="caption" display="block" color="text.secondary" sx={{ overflowWrap: 'anywhere' }}>
              in {folder}
            </Typography>
          )}
          {item.last_error && (
            <Typography variant="caption" display="block" color="error" sx={{ overflowWrap: 'anywhere' }}>
              {item.last_error}
            </Typography>
          )}
          <Stack direction="row" spacing={1} alignItems="center" useFlexGap flexWrap="wrap" sx={{ mt: 0.75 }}>
            <StatusChip status={item.status} />
            {getQueueClassificationBadges(item).map((badge) => (
              <Chip key={`${item.id}-${badge.label}`} label={badge.label} size="small" color={badge.color} variant={badge.variant || 'filled'} />
            ))}
            <Typography variant="caption" color="text.secondary">
              {item.media_duration_ms != null ? formatDuration(item.media_duration_ms) : 'Length unknown'}
            </Typography>
          </Stack>
          <Typography variant="body2" sx={{ mt: 0.75, overflowWrap: 'anywhere' }}>
            {match ? `${match}${item.best_match?.year ? ` (${item.best_match.year})` : ''}` : 'No match yet'}
            {' · Confidence '}
            <IngressConfidenceWithExplanation item={item}>
              {item.confidence_score ?? '—'}
            </IngressConfidenceWithExplanation>
          </Typography>
          {item.proposed_path && (
            <Typography variant="caption" display="block" color="text.secondary" sx={{ fontStyle: 'italic', overflowWrap: 'anywhere' }}>
              → {item.proposed_path}
            </Typography>
          )}
          {isAwaitingDestination(item) && (
            <Typography variant="caption" display="block" color="text.secondary" sx={{ fontStyle: 'italic' }}>
              No destination yet, stays in place
            </Typography>
          )}
          {item.parsed_info?.review_reason && (
            <Typography
              variant="caption"
              display="block"
              color={item.parsed_info.ambiguous_match ? 'warning.main' : 'text.secondary'}
              sx={{ overflowWrap: 'anywhere' }}
            >
              {item.parsed_info.review_reason}
            </Typography>
          )}
          <Stack direction="row" spacing={1} alignItems="center" useFlexGap flexWrap="wrap" sx={{ mt: 1 }}>
            <FormControl size="small" sx={{ minWidth: 150, flex: '1 1 150px' }}>
              <InputLabel id={`classification-override-card-${item.id}`}>Override</InputLabel>
              <Select
                labelId={`classification-override-card-${item.id}`}
                value={item.classification_override || 'auto'}
                label="Override"
                disabled={!isClassificationEditable(item) || working}
                onChange={(event) => onReclassify([item.id], event.target.value as QueueClassificationOverride)}
              >
                {CLASSIFICATION_OPTIONS.map((option) => (
                  <MenuItem key={option.value} value={option.value}>{option.label}</MenuItem>
                ))}
              </Select>
            </FormControl>
            <Box sx={{ display: 'flex', gap: 0.5 }}>
              {(item.status === 'failed' || item.status === 'needs_review') && (
                <Tooltip title="Retry">
                  <IconButton size="small" aria-label={`Retry ${item.file_name}`} onClick={() => onRetry(item.id)}>
                    <Replay fontSize="small" />
                  </IconButton>
                </Tooltip>
              )}
              {(item.status === 'needs_review' || item.status === 'failed') && (
                <Tooltip title="Assign manually">
                  <IconButton size="small" aria-label={`Assign ${item.file_name}`} onClick={() => onAssign([item.id])}>
                    <Edit fontSize="small" color="primary" />
                  </IconButton>
                </Tooltip>
              )}
              {(item.status === 'needs_review' || item.status === 'auto_assigned') && (
                <Tooltip title="Mark done">
                  <IconButton size="small" aria-label={`Mark ${item.file_name} done`} onClick={() => onMarkDone(item.id)}>
                    <CheckCircle fontSize="small" color="success" />
                  </IconButton>
                </Tooltip>
              )}
              {item.status === 'needs_review' && (
                <Tooltip title="Dismiss">
                  <IconButton size="small" aria-label={`Dismiss ${item.file_name}`} onClick={() => onMarkFailed(item.id)}>
                    <Cancel fontSize="small" color="error" />
                  </IconButton>
                </Tooltip>
              )}
            </Box>
          </Stack>
        </Box>
      </Stack>
    </Box>
  );
};

export default IngressQueueItemCard;
