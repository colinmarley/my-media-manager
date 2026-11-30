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
import { DeleteOutline, HistoryOutlined, RefreshOutlined } from '@mui/icons-material';

import ConfirmDialog from '@/components/ui/ConfirmDialog';
import EmptyState from '@/components/ui/EmptyState';
import { PAGE_PURPOSE } from '@/components/shell/navConfig';
import { PageContainer, PageHeader } from '@/components/ui/PageHeader';
import PageHelp from '@/components/help/PageHelp';
import { useNotify } from '@/context/NotificationContext';
import ActivityService, {
  ACTIVITY_FILTERS,
  ACTIVITY_PAGE_SIZE,
  DELETED_VIEW,
  activityKindLabel,
  folderOf,
  restoreConfirmCopy,
  restoreErrorText,
  undoConfirmCopy,
  undoErrorText,
  undoLabel,
  type ActivityEntry,
  type ActivityFilter,
  type ActivityPage,
  type ActivityView,
  type DeletedEntry,
  type DeletedPage,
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

/** One deleted record: what it was and what was linked to it. */
function DeletedDetails({ entry }: { entry: DeletedEntry }) {
  return (
    <>
      <Typography component="div" variant="caption" color="text.secondary" sx={{ display: { xs: 'block', sm: 'none' } }}>
        {entry.kindLabel} · deleted {formatWhen(entry.deletedAt)}
      </Typography>
      <Typography variant="body2" sx={{ overflowWrap: 'anywhere' }}>{entry.name}</Typography>
      {entry.linked && (
        <Typography component="div" variant="caption" color="text.secondary">Had linked: {entry.linked}</Typography>
      )}
      {entry.note && <Typography component="div" variant="caption" color="text.secondary">{entry.note}</Typography>}
    </>
  );
}

function DeletedAction({ entry, busy, onRestore }: { entry: DeletedEntry; busy: boolean; onRestore: (entry: DeletedEntry) => void }) {
  if (entry.state === 'restored') {
    return <Typography variant="caption" color="text.secondary">Restored {formatWhen(entry.restoredAt)}</Typography>;
  }
  if (!entry.canRestore) {
    return <Typography variant="caption" color="text.secondary">Cannot be restored</Typography>;
  }
  return (
    <Button size="small" variant="outlined" disabled={busy} onClick={() => onRestore(entry)} aria-label={`Restore ${entry.name}`}>
      Restore
    </Button>
  );
}

export default function ActivityRoute() {
  const notify = useNotify();
  const [filter, setFilter] = useState<ActivityView>('all');
  const [page, setPage] = useState<ActivityPage | null>(null);
  const [deleted, setDeleted] = useState<DeletedPage | null>(null);
  const [deletedTotal, setDeletedTotal] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [pending, setPending] = useState<ActivityEntry | null>(null);
  const [pendingRestore, setPendingRestore] = useState<DeletedEntry | null>(null);
  const [busy, setBusy] = useState(false);
  const showingDeleted = filter === DELETED_VIEW;

  /** Loads the first `count` entries of the view (a reload keeps what "Show more" had opened). */
  const load = useCallback(async (view: ActivityView, count: number) => {
    setLoading(true);
    try {
      if (view === DELETED_VIEW) {
        const next = await ActivityService.getDeleted(0, count);
        setDeleted(next);
        setDeletedTotal(next.total);
      } else {
        const [next, gone] = await Promise.all([
          ActivityService.getActivity(view, 0, count),
          ActivityService.getDeleted(0, 1).catch(() => null),
        ]);
        setPage(next);
        if (gone) setDeletedTotal(gone.total);
      }
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not load the activity list.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    setPage(null);
    setDeleted(null);
    void load(filter, ACTIVITY_PAGE_SIZE);
  }, [filter, load]);

  const shown = (showingDeleted ? deleted?.items.length : page?.items.length) ?? 0;
  const reload = () => load(filter, Math.max(ACTIVITY_PAGE_SIZE, shown));

  const confirmRestore = async () => {
    if (!pendingRestore) return;
    setBusy(true);
    try {
      const result = await ActivityService.restoreDeleted(pendingRestore);
      // With problems the message names what could not be brought back: shown as info, not success.
      notify(result.message, result.problems.length > 0 ? 'info' : 'success');
    } catch (err) {
      notify(restoreErrorText(err), 'error');
    } finally {
      setBusy(false);
      setPendingRestore(null);
      await reload();
    }
  };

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

  const copy = pending ? undoConfirmCopy(pending) : pendingRestore ? restoreConfirmCopy(pendingRestore) : null;

  let body: React.ReactNode;
  if (showingDeleted) {
    if (!deleted) {
      body = error ? null : <Skeleton variant="rounded" height={200} aria-label="Loading deleted items" />;
    } else if (deleted.items.length === 0) {
      body = (
        <EmptyState
          icon={<DeleteOutline />}
          title="Nothing deleted"
          description="Titles, discs, tapes, releases, wishlist entries and locations you delete are kept here for a while, so they can be restored."
        />
      );
    } else {
      body = (
        <>
          <TableContainer sx={{ border: `1px solid ${borders.default}`, borderRadius: 1, bgcolor: surfaces.paper }}>
            <Table size="small" aria-label="Deleted">
              <TableHead>
                <TableRow>
                  <TableCell sx={{ color: 'text.secondary', whiteSpace: 'nowrap', ...wideOnly }}>Deleted</TableCell>
                  <TableCell sx={{ color: 'text.secondary', ...wideOnly }}>What</TableCell>
                  <TableCell sx={{ color: 'text.secondary' }}>Item</TableCell>
                  <TableCell align="right" sx={{ color: 'text.secondary' }}>Restore</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {deleted.items.map((entry) => (
                  <TableRow key={entry.id} hover sx={{ opacity: entry.state === 'restored' ? 0.6 : 1, verticalAlign: 'top' }}>
                    <TableCell sx={{ whiteSpace: 'nowrap', ...wideOnly }}>{formatWhen(entry.deletedAt)}</TableCell>
                    <TableCell sx={wideOnly}>
                      <Chip size="small" variant="outlined" label={entry.kindLabel} />
                    </TableCell>
                    <TableCell component="th" scope="row"><DeletedDetails entry={entry} /></TableCell>
                    <TableCell align="right" sx={{ minWidth: { xs: 88, sm: 120 } }}>
                      <DeletedAction entry={entry} busy={busy} onRestore={setPendingRestore} />
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </TableContainer>
          {shown < deleted.total && (
            <Box sx={{ display: 'flex', justifyContent: 'center', mt: 2 }}>
              <Button onClick={() => void load(filter, shown + ACTIVITY_PAGE_SIZE)} disabled={loading}>
                {loading ? 'Loading…' : `Show more (${(deleted.total - shown).toLocaleString()} left)`}
              </Button>
            </Box>
          )}
        </>
      );
    }
  } else if (!page) {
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
        onChange={(_, next: ActivityView | null) => next && setFilter(next)}
        aria-label="Show"
        sx={{ mb: 2 }}
      >
        {ACTIVITY_FILTERS.map(({ key, label }) => (
          <ToggleButton key={key} value={key}>
            {label}{page ? ` (${page.counts[key].toLocaleString()})` : ''}
          </ToggleButton>
        ))}
        <ToggleButton value={DELETED_VIEW}>
          Deleted{deletedTotal != null ? ` (${deletedTotal.toLocaleString()})` : ''}
        </ToggleButton>
      </ToggleButtonGroup>
      {body}
      {copy && (
        <ConfirmDialog
          open
          title={copy.title}
          description={copy.description}
          confirmLabel={copy.confirmLabel}
          busy={busy}
          onConfirm={() => void (pending ? confirmUndo() : confirmRestore())}
          onClose={() => { setPending(null); setPendingRestore(null); }}
        />
      )}
    </PageContainer>
  );
}
