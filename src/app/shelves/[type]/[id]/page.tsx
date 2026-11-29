'use client';

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { useParams, useRouter } from 'next/navigation';
import {
  Alert, Box, Button, Chip, Paper, Skeleton, Stack,
  Table, TableBody, TableCell, TableContainer, TableHead, TableRow, Typography,
} from '@mui/material';
import ArrowBackIcon from '@mui/icons-material/ArrowBack';
import PrintOutlinedIcon from '@mui/icons-material/PrintOutlined';

import { PageContainer, PageHeader } from '@/components/ui/PageHeader';
import EmptyState from '@/components/ui/EmptyState';
import ConfirmDialog from '@/components/ui/ConfirmDialog';
import { useNotify } from '@/context/NotificationContext';
import useDiscs from '@/hooks/catalog/useDiscs';
import useTapes from '@/hooks/catalog/useTapes';
import { mergeDisc } from '@/service/catalog/DiscCatalogService';
import { mergeTape } from '@/service/catalog/TapeCatalogService';
import {
  deleteLocationMeta, fillLabel, listLocations, locationHref, StorageLocation, storageTypeFromRoute,
} from '@/service/catalog/StorageLocationService';
import { CatalogDisc } from '@/types/catalog/Disc.type';
import { CatalogTape } from '@/types/catalog/Tape.type';
import { currentLoan } from '@/utils/loanUtils';
import QuickAddDiscs from '@/app/discs/_components/QuickAddDiscs';
import LocationQr from '../../_components/LocationQr';
import { PutInShelfDialog, ShelfDetailsDialog, ShelfRenameDialog } from '../../_components/ShelfDialogs';

type Row = { kind: 'disc'; item: CatalogDisc } | { kind: 'tape'; item: CatalogTape };

/** One box or binder: what is in it, its label, and the ways to fill it. */
export default function ShelfPage() {
  const params = useParams<{ type?: string; id?: string }>();
  const router = useRouter();
  const notify = useNotify();
  const storageType = storageTypeFromRoute(params?.type);
  const storageId = decodeURIComponent(params?.id ?? '');

  const [locations, setLocations] = useState<StorageLocation[] | null>(null);
  const [error, setError] = useState('');
  const { discs, loading: discsLoading, refetch: refetchDiscs } = useDiscs();
  const { tapes, loading: tapesLoading, refetch: refetchTapes } = useTapes();
  const [dialog, setDialog] = useState<'details' | 'rename' | 'put' | 'quick' | 'remove' | null>(null);
  const [takingOut, setTakingOut] = useState<string | null>(null);

  const loadLocations = useCallback(async () => {
    setError('');
    try {
      setLocations(await listLocations());
    } catch (e) {
      setError(e instanceof Error ? e.message : 'This box or binder could not be loaded.');
    }
  }, []);

  useEffect(() => {
    void loadLocations();
  }, [loadLocations]);

  const reload = useCallback(() => {
    void loadLocations();
    void refetchDiscs();
    void refetchTapes();
  }, [loadLocations, refetchDiscs, refetchTapes]);

  const location = useMemo(
    () => locations?.find((l) => l.storageType === storageType && l.storageId === storageId) ?? null,
    [locations, storageType, storageId],
  );
  const rows = useMemo<Row[]>(() => {
    const here = (item: { storageType?: string | null; storageId?: string | null }) =>
      item.storageType === storageType && item.storageId === storageId;
    return [
      ...discs.filter(here).map((item) => ({ kind: 'disc' as const, item })),
      ...tapes.filter(here).map((item) => ({ kind: 'tape' as const, item })),
    ].sort((a, b) => (a.item.title ?? '').localeCompare(b.item.title ?? ''));
  }, [discs, tapes, storageType, storageId]);

  const label = `${storageType ?? ''} ${storageId}`.trim();
  const itemsLoading = discsLoading || tapesLoading;

  const takeOut = async (row: Row) => {
    setTakingOut(`${row.kind}:${row.item.id}`);
    try {
      const cleared = { storageType: null, storageId: null };
      if (row.kind === 'disc') await mergeDisc(row.item.id, cleared);
      else await mergeTape(row.item.id, cleared);
      notify(`"${row.item.title}" is no longer in ${label}.`, 'success');
      reload();
    } catch (e) {
      notify(e instanceof Error ? e.message : 'Could not take it out.', 'error');
    } finally {
      setTakingOut(null);
    }
  };

  const back = (
    <Button component={Link} href="/shelves" variant="text" startIcon={<ArrowBackIcon />}>Back to Shelves</Button>
  );

  if (!storageType || !storageId) {
    return (
      <PageContainer>
        <PageHeader title="Shelves" actions={back} />
        <Alert severity="warning">This is not the address of a box or binder.</Alert>
      </PageContainer>
    );
  }

  return (
    <PageContainer>
      <PageHeader
        title={label}
        subtitle={location?.name || (location ? 'No name yet. "Edit details" gives it one.' : undefined)}
        actions={
          <>
            {back}
            {location && (
              <>
                <Button variant="outlined" size="small" onClick={() => setDialog('details')}>Edit details</Button>
                <Button variant="outlined" size="small" onClick={() => setDialog('rename')}>Change ID</Button>
                <Button
                  component={Link} href={`/shelves/labels?only=${encodeURIComponent(`${storageType}:${storageId}`)}`}
                  variant="outlined" size="small" startIcon={<PrintOutlinedIcon />}
                >
                  Print label
                </Button>
              </>
            )}
          </>
        }
      />

      {error && (
        <Alert severity="error" sx={{ mb: 2 }} action={<Button color="inherit" size="small" onClick={() => void loadLocations()}>Retry</Button>}>
          {error}
        </Alert>
      )}
      {!locations && !error && <Skeleton variant="rounded" height={200} aria-label="Loading" />}

      {locations && !location && (
        <EmptyState
          title={`There is no ${label}`}
          description="It may have been given another ID, or it was empty and its details were removed."
          action={<Button component={Link} href="/shelves" variant="contained">All boxes and binders</Button>}
        />
      )}

      {location && (
        <Stack direction={{ xs: 'column', md: 'row' }} spacing={3} alignItems="flex-start">
          <Box sx={{ flex: 1, minWidth: 0, width: '100%' }}>
            <Stack direction="row" spacing={1} alignItems="center" useFlexGap flexWrap="wrap" sx={{ mb: 2 }}>
              <Typography variant="h5" component="h2" sx={{ flexGrow: 1 }}>
                In it: {fillLabel(location)}
              </Typography>
              <Button variant="contained" size="small" onClick={() => setDialog('quick')}>Add new discs</Button>
              <Button variant="outlined" size="small" onClick={() => setDialog('put')}>Put discs here</Button>
            </Stack>
            {location.capacity != null && location.itemCount > location.capacity && (
              <Alert severity="warning" sx={{ mb: 2 }}>It holds more than its capacity of {location.capacity}.</Alert>
            )}

            {itemsLoading && rows.length === 0 && <Skeleton variant="rounded" height={120} aria-label="Loading contents" />}
            {!itemsLoading && rows.length === 0 && (
              <EmptyState
                compact
                title="Nothing in it yet"
                description={'"Add new discs" enters discs you have not catalogued. "Put discs here" files ones you already have.'}
                action={<Button onClick={() => setDialog('remove')} color="inherit" size="small">Remove this {storageType.toLowerCase()}</Button>}
              />
            )}
            {rows.length > 0 && (
              <TableContainer component={Paper} variant="outlined">
                <Table size="small">
                  <TableHead>
                    <TableRow>
                      <TableCell>Title</TableCell>
                      <TableCell>Kind</TableCell>
                      <TableCell />
                      <TableCell align="right" />
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {rows.map((row) => {
                      const loan = currentLoan(row.item);
                      const key = `${row.kind}:${row.item.id}`;
                      return (
                        <TableRow key={key} hover>
                          <TableCell>
                            <Link href={`/discs/${row.kind === 'disc' ? 'discs' : 'tapes'}/${row.item.id}`}>{row.item.title}</Link>
                          </TableCell>
                          <TableCell>
                            {row.kind === 'disc' ? (row.item.format ?? 'Disc') : `Tape${row.item.tapeType ? ` · ${row.item.tapeType.toUpperCase()}` : ''}`}
                          </TableCell>
                          <TableCell>
                            {loan && <Chip label={`Lent to ${loan.lentTo}`} size="small" color="secondary" variant="outlined" />}
                          </TableCell>
                          <TableCell align="right">
                            <Button
                              size="small" color="inherit" onClick={() => void takeOut(row)} disabled={takingOut === key}
                              aria-label={`Take ${row.item.title} out of ${label}`}
                            >
                              {takingOut === key ? 'Taking out…' : 'Take out'}
                            </Button>
                          </TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
              </TableContainer>
            )}
            {location.notes && (
              <Typography variant="body2" color="text.secondary" sx={{ mt: 2, overflowWrap: 'anywhere' }}>Notes: {location.notes}</Typography>
            )}
          </Box>

          <Paper variant="outlined" sx={{ p: 2, textAlign: 'center', flexShrink: 0 }} component="aside" aria-label="Label">
            <LocationQr storageType={storageType} storageId={storageId} />
            <Typography variant="subtitle2" sx={{ mt: 1 }}>{label}</Typography>
            <Typography variant="caption" color="text.secondary" sx={{ display: 'block', maxWidth: 160 }}>
              Scan it with the phone app to see what is in here.
            </Typography>
          </Paper>
        </Stack>
      )}

      {location && (
        <>
          <ShelfDetailsDialog
            open={dialog === 'details'} location={location} existing={locations ?? []} suggestedId=""
            onClose={() => setDialog(null)}
            onSaved={() => { notify('Details saved.', 'success'); void loadLocations(); }}
          />
          <ShelfRenameDialog
            open={dialog === 'rename'} location={location} existing={locations ?? []}
            onClose={() => setDialog(null)}
            onRenamed={(newId, moved) => {
              notify(`${label} is now ${storageType} ${newId}${moved ? `; ${moved} ${moved === 1 ? 'item' : 'items'} moved with it` : ''}.`, 'success');
              router.replace(locationHref(storageType, newId));
            }}
          />
          <PutInShelfDialog
            open={dialog === 'put'} location={location} discs={discs} tapes={tapes}
            onClose={() => setDialog(null)}
            onDone={(count) => { notify(`${count} ${count === 1 ? 'item' : 'items'} put in ${label}.`, 'success'); reload(); }}
          />
          <QuickAddDiscs
            open={dialog === 'quick'} location={{ storageType, storageId }}
            onClose={() => { setDialog(null); reload(); }}
            onAdded={() => undefined}
          />
          <ConfirmDialog
            open={dialog === 'remove'}
            title={`Remove ${label}?`}
            description="It is empty, so only its name, capacity and notes are removed. No disc or tape is changed."
            confirmLabel="Remove"
            onClose={() => setDialog(null)}
            onConfirm={() => {
              deleteLocationMeta(storageType, storageId)
                .then(() => {
                  notify(`${label} was removed.`, 'success');
                  router.push('/shelves');
                })
                .catch((e: unknown) => {
                  setDialog(null);
                  notify(e instanceof Error ? e.message : 'Could not remove it.', 'error');
                });
            }}
          />
        </>
      )}
    </PageContainer>
  );
}
