'use client';

import Link from 'next/link';
import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  Skeleton,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  ToggleButton,
  ToggleButtonGroup,
  Typography,
} from '@mui/material';
import { HistoryOutlined, RefreshOutlined } from '@mui/icons-material';

import ConfirmDialog from '@/components/ui/ConfirmDialog';
import EmptyState from '@/components/ui/EmptyState';
import { PAGE_PURPOSE } from '@/components/shell/navConfig';
import { PageContainer, PageHeader } from '@/components/ui/PageHeader';
import PageHelp from '@/components/help/PageHelp';
import { useNotify } from '@/context/NotificationContext';
import ActivityService, {
  ACTIVITY_FILTERS,
  ACTIVITY_PAGE_SIZE,
  activityKindLabel,
  folderOf,
  undoConfirmCopy,
  undoErrorText,
  undoLabel,
  type ActivityEntry,
  type ActivityFilter,
  type ActivityPage,
} from '@/service/activity/ActivityService';
import { borders, fontFamilies, surfaces } from '@/theme/tokens';

const formatWhen = (iso: string | null) =>
  iso ? new Date(iso).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : '';

const pathSx = { fontFamily: fontFamilies.mono, fontSize: '0.72rem', color: 'text.secondary', overflowWrap: 'anywhere' } as const;

const wideOnly = { display: { xs: 'none', sm: 'table-cell' } } as const;

function EntryPaths({ entry }: { entry: ActivityEntry }) {
  const closed = entry.kind === 'ignored' || entry.kind === 'dismissed';
  return (
    <>
      {/* On a phone the When and What columns are hidden and shown here instead. */}
      <Typography component="div" variant="caption" color="text.secondary" sx={{ display: { xs: 'block', sm: 'none' } }}>
        {activityKindLabel(entry.kind)} · {formatWhen(entry.at)}
      </Typography>
      <Typography variant="body2" sx={{ overflowWrap: 'anywhere' }}>
        {entry.name}
        {entry.fileCount > 1 && (
          <Typography component="span" variant="caption" color="text.secondary"> and {entry.fileCount - 1} more</Typography>
        )}
      </Typography>
      {closed ? (
        <Typography component="div" sx={pathSx}>in {folderOf(entry.from)}</Typography>
      ) : (
        <>
          <Typography component="div" sx={pathSx}>from {entry.from}</Typography>
          <Typography component="div" sx={pathSx}>to {entry.to}</Typography>
        </>
      )}
      {entry.state === 'failed' && entry.error && (
        <Typography component="div" variant="caption" color="error">{entry.error}</Typography>
      )}
    </>
  );
}

function EntryAction({ entry, busy, onUndo }: { entry: ActivityEntry; busy: boolean; onUndo: (entry: ActivityEntry) => void }) {
  if (entry.state === 'undone') {
    return <Typography variant="caption" color="text.secondary">Undone {formatWhen(entry.undoneAt)}</Typography>;
  }
  if (entry.state === 'failed') {
    return <Typography variant="caption" color="error">Did not happen</Typography>;
  }
  if (!entry.canUndo) {
    return <Typography variant="caption" color="text.secondary">{entry.blockedReason ?? 'Cannot be undone'}</Typography>;
  }
  return (
    <Button size="small" variant="outlined" disabled={busy} onClick={() => onUndo(entry)} aria-label={`${undoLabel(entry)} ${entry.name}`}>
      {undoLabel(entry)}
    </Button>
  );
}

export default function ActivityRoute() {
  const notify = useNotify();
  const [filter, setFilter] = useState<ActivityFilter>('all');
  const [page, setPage] = useState<ActivityPage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [pending, setPending] = useState<ActivityEntry | null>(null);
  const [busy, setBusy] = useState(false);

  /** Loads the first `count` entries of the filter (a reload keeps what "Show more" had opened). */
  const load = useCallback(async (kind: ActivityFilter, count: number) => {
    setLoading(true);
    try {
      setPage(await ActivityService.getActivity(kind, 0, count));
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not load the activity list.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    setPage(null);
    void load(filter, ACTIVITY_PAGE_SIZE);
  }, [filter, load]);

  const shown = page?.items.length ?? 0;
  const reload = () => load(filter, Math.max(ACTIVITY_PAGE_SIZE, shown));

  const confirmUndo = async () => {
    if (!pending) return;
    setBusy(true);
    try {
      const result = await ActivityService.undoActivity(pending);
      notify(result.message, result.success ? 'success' : 'error');
    } catch (err) {
      notify(undoErrorText(err), 'error');
    } finally {
      setBusy(false);
      setPending(null);
      await reload();
    }
  };

  const copy = pending ? undoConfirmCopy(pending) : null;

  let body: React.ReactNode;
  if (!page) {
    body = error ? null : <Skeleton variant="rounded" height={200} aria-label="Loading activity" />;
  } else if (page.items.length === 0) {
    body = (
      <EmptyState
        icon={<HistoryOutlined />}
        title="Nothing here yet"
        description="Files the app moves, renames or sets aside show up here, with a way to take each one back."
        action={<Button variant="outlined" component={Link} href="/inbox">Open the Inbox</Button>}
      />
    );
  } else {
    body = (
      <>
        <TableContainer sx={{ border: `1px solid ${borders.default}`, borderRadius: 1, bgcolor: surfaces.paper }}>
          <Table size="small" aria-label="Activity">
            <TableHead>
              <TableRow>
                <TableCell sx={{ color: 'text.secondary', whiteSpace: 'nowrap', ...wideOnly }}>When</TableCell>
                <TableCell sx={{ color: 'text.secondary', ...wideOnly }}>What</TableCell>
                <TableCell sx={{ color: 'text.secondary' }}>File</TableCell>
                <TableCell align="right" sx={{ color: 'text.secondary' }}>Undo</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {page.items.map((entry) => (
                <TableRow key={entry.id} hover sx={{ opacity: entry.state === 'undone' ? 0.6 : 1, verticalAlign: 'top' }}>
                  <TableCell sx={{ whiteSpace: 'nowrap', ...wideOnly }}>{formatWhen(entry.at)}</TableCell>
                  <TableCell sx={wideOnly}>
                    <Chip size="small" variant="outlined" label={activityKindLabel(entry.kind)} />
                  </TableCell>
                  <TableCell component="th" scope="row"><EntryPaths entry={entry} /></TableCell>
                  <TableCell align="right" sx={{ minWidth: { xs: 88, sm: 120 } }}>
                    <EntryAction entry={entry} busy={busy} onUndo={setPending} />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>
        {shown < page.total && (
          <Box sx={{ display: 'flex', justifyContent: 'center', mt: 2 }}>
            <Button onClick={() => void load(filter, shown + ACTIVITY_PAGE_SIZE)} disabled={loading}>
              {loading ? 'Loading…' : `Show more (${(page.total - shown).toLocaleString()} left)`}
            </Button>
          </Box>
        )}
      </>
    );
  }

  return (
    <PageContainer>
      <PageHeader
        title="Activity"
        subtitle={PAGE_PURPOSE.activity}
        actions={(
          <Button
            variant="outlined"
            onClick={() => void reload()}
            startIcon={loading ? <CircularProgress size={14} color="inherit" /> : <RefreshOutlined />}
          >
            Refresh
          </Button>
        )}
      />
      <PageHelp page="activity" />
      {error && (
        <Alert severity="error" sx={{ mb: 2 }} action={<Button color="inherit" size="small" onClick={() => void reload()}>Retry</Button>}>
          Could not load the activity list: {error}
        </Alert>
      )}
      <ToggleButtonGroup
        exclusive
        size="small"
        value={filter}
        onChange={(_, next: ActivityFilter | null) => next && setFilter(next)}
        aria-label="Show"
        sx={{ mb: 2 }}
      >
        {ACTIVITY_FILTERS.map(({ key, label }) => (
          <ToggleButton key={key} value={key}>
            {label}{page ? ` (${page.counts[key].toLocaleString()})` : ''}
          </ToggleButton>
        ))}
      </ToggleButtonGroup>
      {body}
      {copy && (
        <ConfirmDialog
          open
          title={copy.title}
          description={copy.description}
          confirmLabel={copy.confirmLabel}
          busy={busy}
          onConfirm={() => void confirmUndo()}
          onClose={() => setPending(null)}
        />
      )}
    </PageContainer>
  );
}
