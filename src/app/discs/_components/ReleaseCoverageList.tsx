'use client';

import React, { useCallback, useEffect, useState } from 'react';
import Link from 'next/link';
import {
  Alert, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, Paper, Skeleton, Stack,
  Switch, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, Typography,
} from '@mui/material';
import EmptyState from '@/components/ui/EmptyState';
import {
  CoverageSummary, getReleaseCoverage, isIncomplete, packagingLabel, plural, progressLabel, releaseSummary,
  ReleaseCoverage, sortByGap, stateLabel, targetLabel,
} from '@/service/catalog/ReleaseCoverageService';
import SuggestedFilesPanel from './SuggestedFilesPanel';

const STATE_COLOR = { complete: 'success', partial: 'warning', none: 'default', skipped: 'default' } as const;

export function releaseHref(id: string): string {
  return `/discs/sets/${encodeURIComponent(id)}`;
}

export interface ReleaseCoverageListProps {
  /** Opens the "new disc" dialog, for the empty state. */
  onAddDisc?: () => void;
}

/**
 * Every box set, case and disc with what it should give you and what is
 * linked, worst gaps first. Rows with likely files offer to link them.
 */
export default function ReleaseCoverageList({ onAddDisc }: ReleaseCoverageListProps) {
  const [data, setData] = useState<CoverageSummary | null>(null);
  const [error, setError] = useState('');
  const [incompleteOnly, setIncompleteOnly] = useState(false);
  const [withFilesOnly, setWithFilesOnly] = useState(false);
  const [linking, setLinking] = useState<ReleaseCoverage | null>(null);

  const load = useCallback(async () => {
    setError('');
    try {
      setData(await getReleaseCoverage());
    } catch (e) {
      setError(`The list could not be loaded. ${e instanceof Error ? e.message : ''}`.trim());
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  if (error) {
    return (
      <Alert severity="error" action={<Button color="inherit" size="small" onClick={() => void load()}>Retry</Button>}>
        {error}
      </Alert>
    );
  }
  if (!data) return <Skeleton variant="rounded" height={160} aria-label="Loading box sets" />;

  const all = data.perRelease ?? [];
  if (all.length === 0) {
    return (
      <EmptyState
        title="Nothing to compare yet"
        description="Add the discs and box sets you own. Then this list shows, for each one, which files you have and which are missing."
        action={onAddDisc && <Button variant="contained" onClick={onAddDisc}>Add a disc</Button>}
      />
    );
  }

  const incomplete = all.filter(isIncomplete);
  const withFiles = all.filter((r) => r.candidates > 0);
  let rows = all;
  if (incompleteOnly) rows = rows.filter(isIncomplete);
  if (withFilesOnly) rows = rows.filter((r) => r.candidates > 0);
  rows = sortByGap(rows);

  return (
    <>
      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2} alignItems={{ sm: 'center' }} justifyContent="space-between" sx={{ mb: 2 }}>
        <Typography variant="body2" color="text.secondary">
          {incomplete.length === 0
            ? 'None of them is missing files.'
            : `${incomplete.length} of ${all.length} still ${incomplete.length === 1 ? 'needs' : 'need'} files.`}
        </Typography>
        <Stack direction="row" spacing={2}>
          <FormControlLabel
            control={<Switch size="small" checked={incompleteOnly} onChange={(e) => setIncompleteOnly(e.target.checked)} />}
            label="Incomplete only"
          />
          <FormControlLabel
            control={<Switch size="small" checked={withFilesOnly} onChange={(e) => setWithFilesOnly(e.target.checked)} />}
            label="Has files to link"
          />
        </Stack>
      </Stack>

      {withFiles.length > 0 && !withFilesOnly && (
        <Alert
          severity="info" sx={{ mb: 2 }}
          action={<Button color="inherit" size="small" onClick={() => setWithFilesOnly(true)}>Show them</Button>}
        >
          {plural(withFiles.length, 'box set or disc has', 'box sets and discs have')} files in the library that probably came from {withFiles.length === 1 ? 'it' : 'them'} but are not linked.
        </Alert>
      )}

      {rows.length === 0 ? (
        <EmptyState
          compact
          title={incompleteOnly && !withFilesOnly ? 'Nothing is missing' : 'Nothing matches these filters'}
          description={incompleteOnly && !withFilesOnly
            ? 'Every box set and disc has all its files.'
            : 'Turn a filter off to see the rest.'}
        />
      ) : (
        <TableContainer component={Paper} variant="outlined">
          <Table size="small" aria-label="Box sets and discs">
            <TableHead>
              <TableRow>
                <TableCell>Box set or disc</TableCell>
                <TableCell>What it should give you</TableCell>
                <TableCell align="right">Missing</TableCell>
                <TableCell>Status</TableCell>
                <TableCell align="right" />
              </TableRow>
            </TableHead>
            <TableBody>
              {rows.map((r) => (
                <TableRow key={r.id} hover>
                  <TableCell>
                    <Link href={releaseHref(r.id)}>{r.title}</Link>
                    <Typography variant="caption" color="text.secondary" display="block">
                      {[packagingLabel(r.packaging), r.edition, plural(r.discCount, 'disc')].filter(Boolean).join(' · ')}
                    </Typography>
                  </TableCell>
                  <TableCell>
                    <Typography variant="body2">{releaseSummary(r)}</Typography>
                    {r.contents.length > 1 && (
                      <Typography variant="caption" color="text.secondary" component="div">
                        {r.contents.map((c) => `${targetLabel(c)}: ${progressLabel(c)}`).join(' · ')}
                      </Typography>
                    )}
                  </TableCell>
                  <TableCell align="right">
                    {r.missing > 0 ? r.missing : r.unknownTargets > 0 && r.state !== 'complete' ? '?' : '—'}
                  </TableCell>
                  <TableCell>
                    <Stack direction="row" spacing={0.5} flexWrap="wrap" useFlexGap>
                      <Chip label={stateLabel(r.state)} size="small" color={STATE_COLOR[r.state]} variant="outlined" />
                      {r.incompleteSet && r.expectedDiscCount && (
                        <Chip label={`${r.discCount} of ${r.expectedDiscCount} discs added`} size="small" variant="outlined" />
                      )}
                    </Stack>
                  </TableCell>
                  <TableCell align="right">
                    {r.candidates > 0 && (
                      <Button size="small" onClick={() => setLinking(r)} aria-label={`Link files to ${r.title}`}>
                        {plural(r.candidates, 'file')} to link
                      </Button>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>
      )}

      <Dialog open={!!linking} onClose={() => setLinking(null)} maxWidth="md" fullWidth aria-labelledby="link-files-title">
        <DialogTitle id="link-files-title">Files for {linking?.title}</DialogTitle>
        <DialogContent>
          {linking && (
            <SuggestedFilesPanel releaseId={linking.id} releaseTitle={linking.title} onLinked={() => void load()} />
          )}
        </DialogContent>
        <DialogActions>
          {linking && <Button component={Link} href={releaseHref(linking.id)}>Open its page</Button>}
          <Button onClick={() => setLinking(null)}>Close</Button>
        </DialogActions>
      </Dialog>
    </>
  );
}
