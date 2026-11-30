'use client';

import React, { useCallback, useEffect, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import {
  Alert, Button, LinearProgress, Paper, Skeleton, Stack,
  Table, TableBody, TableCell, TableContainer, TableHead, TableRow, Typography,
} from '@mui/material';
import AddIcon from '@mui/icons-material/Add';
import PrintOutlinedIcon from '@mui/icons-material/PrintOutlined';

import { PageContainer, PageHeader } from '@/components/ui/PageHeader';
import PageHelp from '@/components/help/PageHelp';
import EmptyState from '@/components/ui/EmptyState';
import { PAGE_PURPOSE } from '@/components/shell/navConfig';
import useDiscs from '@/hooks/catalog/useDiscs';
import useTapes from '@/hooks/catalog/useTapes';
import {
  fillLabel, listLocations, locationHref, nextStorageId, StorageLocation,
} from '@/service/catalog/StorageLocationService';
import { ShelfDetailsDialog } from './_components/ShelfDialogs';

/** Shelves: every box and binder with how full it is. Open one to see what is in it. */
export default function ShelvesPage() {
  const router = useRouter();
  const [locations, setLocations] = useState<StorageLocation[] | null>(null);
  const [error, setError] = useState('');
  const [newOpen, setNewOpen] = useState(false);
  const { discs, loading: discsLoading } = useDiscs();
  const { tapes, loading: tapesLoading } = useTapes();

  const load = useCallback(async () => {
    setError('');
    try {
      setLocations(await listLocations());
    } catch (e) {
      setError(e instanceof Error ? e.message : 'The list could not be loaded.');
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const owned = discs.length + tapes.length;
  const loose = discs.filter((d) => !d.storageId).length + tapes.filter((t) => !t.storageId).length;
  const countsReady = !discsLoading && !tapesLoading;

  return (
    <PageContainer>
      <PageHeader
        title="Shelves"
        subtitle={PAGE_PURPOSE.shelves}
        actions={
          <>
            {locations && locations.length > 0 && (
              <Button component={Link} href="/shelves/labels" variant="outlined" startIcon={<PrintOutlinedIcon />}>
                Print labels
              </Button>
            )}
            <Button variant="contained" startIcon={<AddIcon />} onClick={() => setNewOpen(true)} disabled={!locations}>
              New box or binder
            </Button>
          </>
        }
      />
      <PageHelp page="shelves" />

      {error && (
        <Alert severity="error" sx={{ mb: 2 }} action={<Button color="inherit" size="small" onClick={() => void load()}>Retry</Button>}>
          {error}
        </Alert>
      )}

      {countsReady && owned > 0 && loose > 0 && (
        <Alert
          severity="info"
          sx={{ mb: 2 }}
          action={<Button component={Link} href="/discs?location=none" color="inherit" size="small">Show them</Button>}
        >
          {loose} of your {owned} discs and tapes {loose === 1 ? 'has' : 'have'} no location yet. Open a box or binder and
          use &quot;Put discs here&quot; to file them.
        </Alert>
      )}

      {!locations && !error && <Skeleton variant="rounded" height={160} aria-label="Loading shelves" />}

      {locations && locations.length === 0 && (
        <EmptyState
          title="No boxes or binders yet"
          description="Give each box or binder an ID, print its label, and record which discs are in it. Then the app can tell you where a disc is."
          action={<Button variant="contained" onClick={() => setNewOpen(true)}>Add the first one</Button>}
        />
      )}

      {locations && locations.length > 0 && (
        <TableContainer component={Paper} variant="outlined">
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell>Box or binder</TableCell>
                <TableCell>Name</TableCell>
                <TableCell sx={{ width: 220 }}>In it</TableCell>
                <TableCell>Notes</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {locations.map((location) => {
                const full = location.capacity ? Math.min(100, Math.round((location.itemCount / location.capacity) * 100)) : null;
                return (
                  <TableRow key={`${location.storageType}:${location.storageId}`} hover>
                    <TableCell>
                      <Link href={locationHref(location.storageType, location.storageId)}>
                        {location.storageType} {location.storageId}
                      </Link>
                    </TableCell>
                    <TableCell>{location.name || '—'}</TableCell>
                    <TableCell>
                      <Stack spacing={0.5}>
                        <Typography variant="body2">{fillLabel(location)}</Typography>
                        {full !== null && (
                          <LinearProgress
                            variant="determinate" value={full} color={location.itemCount > (location.capacity ?? 0) ? 'warning' : 'primary'}
                            aria-label={`${location.storageType} ${location.storageId} is ${full}% full`}
                          />
                        )}
                      </Stack>
                    </TableCell>
                    <TableCell sx={{ color: 'text.secondary', maxWidth: 360, overflowWrap: 'anywhere' }}>{location.notes || ''}</TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </TableContainer>
      )}

      <ShelfDetailsDialog
        open={newOpen}
        location={null}
        existing={locations ?? []}
        suggestedId={nextStorageId(locations ?? [])}
        onClose={() => setNewOpen(false)}
        onSaved={(type, id) => router.push(locationHref(type, id))}
      />
    </PageContainer>
  );
}
