'use client';

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Alert, Box, Button, Checkbox, Chip, FormControl, InputLabel, MenuItem, Paper, Select, Skeleton, Stack,
  Table, TableBody, TableCell, TableContainer, TableHead, TableRow, Typography,
} from '@mui/material';
import AddLinkIcon from '@mui/icons-material/AddLink';
import ConfirmDialog from '@/components/ui/ConfirmDialog';
import EmptyState from '@/components/ui/EmptyState';
import { useNotify } from '@/context/NotificationContext';
import { apiErrorStatus } from '@/service/api/apiClient';
import {
  CONFIRM_LINK_OVER, FileSuggestions, fileKind, getFileSuggestions, linkFilesToRelease, plural,
  progressLabel, suggestionReason, targetLabel,
} from '@/service/catalog/ReleaseCoverageService';
import { formatBytes } from '@/utils/format';

export interface PanelDisc {
  id: string;
  title: string;
  discNumber?: number | null;
  format?: string | null;
}

export interface SuggestedFilesPanelProps {
  releaseId: string;
  releaseTitle: string;
  /** The release's discs, so the user can say which one the files came from. */
  discs?: PanelDisc[];
  /** Called after files were linked, to refresh whatever shows coverage. */
  onLinked?: (linked: string[]) => void;
}

function discLabel(d: PanelDisc): string {
  const name = d.discNumber != null ? `Disc ${d.discNumber}` : d.title;
  return d.format ? `${name} (${d.format})` : name;
}

/**
 * What a release should hold, per title, and the library files that probably
 * came from it but are not linked. Tick some or all and link them in one go.
 */
export default function SuggestedFilesPanel({ releaseId, releaseTitle, discs = [], onLinked }: SuggestedFilesPanelProps) {
  const notify = useNotify();
  const [data, setData] = useState<FileSuggestions | null>(null);
  const [error, setError] = useState('');
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [discId, setDiscId] = useState<string>(discs.length === 1 ? discs[0].id : '');
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<string>('');

  const load = useCallback(async () => {
    setError('');
    try {
      const body = await getFileSuggestions(releaseId);
      setData(body);
      setSelected(new Set(body.groups.flatMap((g) => g.files.filter((f) => f.preselected).map((f) => f.id))));
    } catch (e) {
      setError(apiErrorStatus(e) === 404
        ? 'This box set or disc no longer exists.'
        : `The suggested files could not be loaded. ${e instanceof Error ? e.message : ''}`.trim());
    }
  }, [releaseId]);

  useEffect(() => { void load(); }, [load]);
  const onlyDiscId = discs.length === 1 ? discs[0].id : '';
  useEffect(() => { if (onlyDiscId) setDiscId(onlyDiscId); }, [onlyDiscId]);

  const allFiles = useMemo(() => data?.groups.flatMap((g) => g.files) ?? [], [data]);
  const allSelected = allFiles.length > 0 && allFiles.every((f) => selected.has(f.id));
  const someSelected = allFiles.some((f) => selected.has(f.id));

  const toggle = (id: string) => setSelected((prev) => {
    const next = new Set(prev);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  });
  const toggleAll = () => setSelected(allSelected ? new Set() : new Set(allFiles.map((f) => f.id)));

  const chosen = allFiles.filter((f) => selected.has(f.id)).map((f) => f.id);

  const link = async () => {
    setBusy(true);
    try {
      const res = await linkFilesToRelease(releaseId, chosen, discId || null);
      const text = `Linked ${plural(res.linked.length, 'file')} to ${releaseTitle}.`;
      setResult(text);
      notify(text, 'success');
      setConfirmOpen(false);
      await load();
      onLinked?.(res.linked);
    } catch (e) {
      setConfirmOpen(false);
      if (apiErrorStatus(e) === 404) {
        notify('Some of these files no longer exist. Nothing was linked; the list has been refreshed.', 'error');
        await load();
      } else {
        notify(e instanceof Error ? `Nothing was linked. ${e.message}` : 'Nothing was linked.', 'error');
      }
    } finally {
      setBusy(false);
    }
  };

  const onLinkClick = () => {
    if (chosen.length > CONFIRM_LINK_OVER) setConfirmOpen(true);
    else void link();
  };

  if (error) {
    return (
      <Alert severity="error" action={<Button color="inherit" size="small" onClick={() => void load()}>Retry</Button>}>
        {error}
      </Alert>
    );
  }
  if (!data) return <Skeleton variant="rounded" height={120} aria-label="Loading suggested files" />;

  const chosenDisc = discs.find((d) => d.id === discId);

  return (
    <Box>
      {result && <Alert severity="success" sx={{ mb: 2 }} onClose={() => setResult('')}>{result}</Alert>}

      <Typography variant="subtitle2" sx={{ mb: 1 }}>What it should give you</Typography>
      {data.groups.length === 0 ? (
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          Nothing says what is on it yet, so no files can be matched. Open one of its discs and add the title it holds.
        </Typography>
      ) : (
        <Stack component="ul" aria-label="What it should give you" sx={{ listStyle: 'none', p: 0, m: 0, mb: 2 }} spacing={0.5}>
          {data.groups.map((g) => (
            <Stack component="li" key={`${g.mediaType}:${g.mediaId}:${g.seasonNumber}:${g.episodeStart}:${g.episodeEnd}`}
              direction="row" spacing={1} alignItems="center">
              <Typography variant="body2">{targetLabel(g)}:</Typography>
              <Typography variant="body2" color={g.satisfied ? 'success.main' : 'text.secondary'}>{progressLabel(g)}</Typography>
            </Stack>
          ))}
        </Stack>
      )}

      <Typography variant="subtitle2" sx={{ mb: 1 }}>Files that probably came from it</Typography>
      {allFiles.length === 0 ? (
        <EmptyState
          compact
          title={data.groups.length && data.groups.every((g) => g.satisfied) ? 'Nothing is missing' : 'No files to suggest'}
          description={data.groups.length && data.groups.every((g) => g.satisfied)
            ? 'Every title on it has its files linked.'
            : 'No file in the library matches what is on it and is still unlinked. Rip the discs, or check that the files are assigned to the right title.'}
        />
      ) : (
        <>
          <TableContainer component={Paper} variant="outlined">
            <Table size="small" aria-label="Suggested files">
              <TableHead>
                <TableRow>
                  <TableCell padding="checkbox">
                    <Checkbox
                      checked={allSelected} indeterminate={someSelected && !allSelected} onChange={toggleAll}
                      inputProps={{ 'aria-label': 'Select all files' }}
                    />
                  </TableCell>
                  <TableCell>File</TableCell>
                  <TableCell>What it is</TableCell>
                  <TableCell>Why it is suggested</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {data.groups.flatMap((g) => g.files.map((f) => (
                  <TableRow key={f.id} hover onClick={() => toggle(f.id)} sx={{ cursor: 'pointer' }}>
                    <TableCell padding="checkbox">
                      <Checkbox
                        checked={selected.has(f.id)} onChange={() => toggle(f.id)} onClick={(e) => e.stopPropagation()}
                        inputProps={{ 'aria-label': `Select ${f.fileName}` }}
                      />
                    </TableCell>
                    <TableCell>
                      <Typography variant="body2">{f.fileName}</Typography>
                      {f.relativePath && (
                        <Typography variant="caption" color="text.secondary" sx={{ wordBreak: 'break-all' }}>{f.relativePath}</Typography>
                      )}
                    </TableCell>
                    <TableCell sx={{ whiteSpace: 'nowrap' }}>
                      <Typography variant="body2">{fileKind(f)}</Typography>
                      <Typography variant="caption" color="text.secondary">
                        {[f.width && f.height ? `${f.width}x${f.height}` : null, f.fileSize ? formatBytes(f.fileSize, { precision: 'video' }) : null]
                          .filter(Boolean).join(' · ')}
                      </Typography>
                    </TableCell>
                    <TableCell>
                      <Stack direction="row" spacing={1} alignItems="center">
                        {f.fit === 'mismatch' && <Chip label="Size differs" size="small" color="warning" variant="outlined" />}
                        <Typography variant="body2" color="text.secondary">{suggestionReason(f, g, data.formats)}</Typography>
                      </Stack>
                    </TableCell>
                  </TableRow>
                )))}
              </TableBody>
            </Table>
          </TableContainer>

          <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2} alignItems={{ sm: 'center' }} sx={{ mt: 2 }}>
            {discs.length > 1 && (
              <FormControl size="small" sx={{ minWidth: 220 }}>
                <InputLabel id={`link-disc-${releaseId}`}>Which disc</InputLabel>
                <Select
                  labelId={`link-disc-${releaseId}`} label="Which disc" value={discId}
                  onChange={(e) => setDiscId(e.target.value)}
                >
                  <MenuItem value="">Not sure which disc</MenuItem>
                  {discs.map((d) => <MenuItem key={d.id} value={d.id}>{discLabel(d)}</MenuItem>)}
                </Select>
              </FormControl>
            )}
            <Button
              variant="contained" startIcon={<AddLinkIcon />} disabled={!chosen.length || busy} onClick={onLinkClick}
            >
              {chosen.length ? `Link ${plural(chosen.length, 'file')}` : 'Link files'}
            </Button>
            <Typography variant="caption" color="text.secondary">
              {plural(chosen.length, 'file')} of {allFiles.length} ticked.
            </Typography>
          </Stack>
        </>
      )}

      <ConfirmDialog
        open={confirmOpen}
        title={`Link ${plural(chosen.length, 'file')}?`}
        description={`They will be recorded as coming from ${releaseTitle}${chosenDisc ? `, ${discLabel(chosenDisc)}` : ''}.`}
        confirmLabel={`Link ${plural(chosen.length, 'file')}`}
        busy={busy}
        onConfirm={() => void link()}
        onClose={() => setConfirmOpen(false)}
      />
    </Box>
  );
}
