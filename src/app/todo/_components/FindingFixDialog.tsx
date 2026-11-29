'use client';

import React, { useEffect, useMemo, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Checkbox,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Stack,
  Typography,
} from '@mui/material';
import { ArrowDownward } from '@mui/icons-material';

import LibraryComplianceService from '@/service/library/LibraryComplianceService';
import { fontFamilies } from '@/theme/tokens';
import type { ComplianceAction, ComplianceFinding, CompliancePreview } from '@/types/library/LibraryCompliance';

interface Props {
  /** The finding to fix; null keeps the dialog closed. */
  findingId: string | null;
  /** The To-Do row's title, shown while the finding loads. */
  title: string;
  onClose: () => void;
  /** Called after the change was made (or tried), with a sentence for the notification. */
  onApplied: (message: string, ok: boolean) => void;
}

type PreviewRow = CompliancePreview['actions'][number];

const ACTION_VERB: Record<string, string> = { rename: 'Rename', move: 'Move' };
const mono = { fontFamily: fontFamilies.mono, fontSize: '0.8rem', overflowWrap: 'anywhere' } as const;

/** A rename or move that changes something. */
export const isChange = (action: Pick<ComplianceAction, 'actionType' | 'sourcePath' | 'targetPath'>): boolean =>
  (action.actionType === 'rename' || action.actionType === 'move')
  && Boolean(action.sourcePath && action.targetPath)
  && action.sourcePath !== action.targetPath;

/** Why a change cannot be made, in the user's words; null when it can. */
export function blockedReason(row: PreviewRow | undefined): string | null {
  if (!row) return null;
  if (!row.sourceExists) return 'The file or folder is no longer there.';
  if (row.targetExists) return 'Something with the new name is already there.';
  if (!row.canApply) return 'This change cannot be made.';
  return null;
}

const errorText = (error: unknown) => (error instanceof Error && error.message ? error.message : 'Request failed');

/**
 * Shows the renames and moves that fix one name-check finding, checks each against the disk,
 * and carries out the ticked ones. Every change is recorded on the Activity page, where it
 * can be undone.
 */
const FindingFixDialog = ({ findingId, title, onClose, onApplied }: Props) => {
  const [finding, setFinding] = useState<ComplianceFinding | null>(null);
  const [preview, setPreview] = useState<CompliancePreview | null>(null);
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const [error, setError] = useState<string | null>(null);
  const [working, setWorking] = useState(false);

  useEffect(() => {
    setFinding(null);
    setPreview(null);
    setError(null);
    setChecked(new Set());
    if (!findingId) return undefined;
    let cancelled = false;
    (async () => {
      try {
        const loaded = await LibraryComplianceService.getFinding(findingId);
        const changes = loaded.actions.filter(isChange);
        const shown = changes.length > 0
          ? await LibraryComplianceService.previewFinding(findingId, changes.map((action) => action.id))
          : null;
        if (cancelled) return;
        setFinding(loaded);
        setPreview(shown);
        const blocked = new Set((shown?.actions ?? []).filter((row) => blockedReason(row)).map((row) => row.actionId));
        setChecked(new Set(changes.filter((action) => action.selected && !blocked.has(action.id)).map((action) => action.id)));
      } catch (err) {
        if (!cancelled) setError(`Could not load this item: ${errorText(err)}`);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [findingId]);

  const changes = useMemo(() => (finding ? finding.actions.filter(isChange) : []), [finding]);
  const previewById = useMemo(() => new Map((preview?.actions ?? []).map((row) => [row.actionId, row])), [preview]);

  const toggle = (id: string) =>
    setChecked((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const apply = async () => {
    if (!findingId || checked.size === 0) return;
    setWorking(true);
    setError(null);
    try {
      const result = await LibraryComplianceService.applyFinding(findingId, [...checked]);
      const failures = result.results.filter((entry) => !entry.success);
      if (failures.length > 0) {
        onApplied(`Could not make ${failures.length} of ${result.results.length} changes: ${failures[0].error ?? 'unknown error'}`, false);
      } else {
        const n = result.results.length;
        onApplied(`Made ${n} change${n === 1 ? '' : 's'}. You can undo ${n === 1 ? 'it' : 'them'} on the Activity page.`, true);
      }
      onClose();
    } catch (err) {
      setError(`Could not make the change: ${errorText(err)}`);
    } finally {
      setWorking(false);
    }
  };

  const loading = Boolean(findingId) && !finding && !error;

  return (
    <Dialog open={Boolean(findingId)} onClose={working ? undefined : onClose} maxWidth="md" fullWidth aria-labelledby="finding-fix-title">
      <DialogTitle id="finding-fix-title">{title || 'Fix this item'}</DialogTitle>
      <DialogContent>
        {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}
        {loading && <CircularProgress size={24} aria-label="Loading the change" />}
        {finding && changes.length === 0 && (
          <Alert severity="info">
            There is no automatic fix for this one. Change it on disk, then check names again.
          </Alert>
        )}
        {finding && changes.length > 0 && (
          <Stack spacing={2}>
            <Typography variant="body2" color="text.secondary">
              Tick the changes to make. Each one can be undone on the Activity page.
            </Typography>
            {changes.map((action) => {
              const blocked = blockedReason(previewById.get(action.id));
              const verb = ACTION_VERB[action.actionType] ?? 'Change';
              return (
                <Stack key={action.id} direction="row" spacing={1} alignItems="flex-start">
                  <Checkbox
                    size="small"
                    checked={checked.has(action.id)}
                    disabled={Boolean(blocked) || working}
                    onChange={() => toggle(action.id)}
                    slotProps={{ input: { 'aria-label': `${verb} ${action.sourcePath}` } }}
                    sx={{ mt: -0.5 }}
                  />
                  <Box sx={{ minWidth: 0 }}>
                    <Typography variant="body2" sx={{ fontWeight: 500 }}>{verb}</Typography>
                    <Box sx={{ ...mono, color: 'text.secondary' }}>{action.sourcePath}</Box>
                    <ArrowDownward sx={{ fontSize: 14, color: 'text.disabled', display: 'block', my: 0.25 }} aria-label="becomes" />
                    <Box sx={mono}>{action.targetPath}</Box>
                    {blocked && <Typography variant="caption" color="warning.main" component="p" sx={{ mt: 0.5 }}>{blocked}</Typography>}
                  </Box>
                </Stack>
              );
            })}
          </Stack>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={working}>Cancel</Button>
        {changes.length > 0 && (
          <Button variant="contained" onClick={() => void apply()} disabled={working || checked.size === 0}>
            {working ? 'Working…' : `Make ${checked.size} change${checked.size === 1 ? '' : 's'}`}
          </Button>
        )}
      </DialogActions>
    </Dialog>
  );
};

export default FindingFixDialog;
