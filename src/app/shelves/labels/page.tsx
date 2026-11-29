'use client';

import React, { useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { Alert, Box, Button, Checkbox, FormControlLabel, GlobalStyles, Skeleton, Stack, Typography } from '@mui/material';
import ArrowBackIcon from '@mui/icons-material/ArrowBack';
import PrintOutlinedIcon from '@mui/icons-material/PrintOutlined';

import { PageContainer, PageHeader } from '@/components/ui/PageHeader';
import { listLocations, StorageLocation } from '@/service/catalog/StorageLocationService';
import LocationQr from '../_components/LocationQr';

const keyOf = (location: Pick<StorageLocation, 'storageType' | 'storageId'>) => `${location.storageType}:${location.storageId}`;

/** Only the label sheet reaches the printer: the sidebar, header and controls stay on screen. */
const printStyles = (
  <GlobalStyles
    styles={{
      '@media print': {
        'html, body': { background: '#fff !important' },
        'body *': { visibility: 'hidden' },
        '#label-sheet, #label-sheet *': { visibility: 'visible' },
        '#label-sheet': { position: 'absolute', left: 0, top: 0, width: '100%', margin: 0, padding: 0 },
        '@page': { margin: '10mm' },
      },
    }}
  />
);

/**
 * A sheet of QR labels, one per box or binder, to print and stick on. `?only=Box:MED0001`
 * starts with just that one ticked.
 */
export default function ShelfLabelsPage() {
  const [locations, setLocations] = useState<StorageLocation[] | null>(null);
  const [error, setError] = useState('');
  const [picked, setPicked] = useState<Set<string>>(new Set());

  useEffect(() => {
    let cancelled = false;
    listLocations()
      .then((all) => {
        if (cancelled) return;
        setLocations(all);
        const only = new URLSearchParams(window.location.search).get('only');
        const keys = all.map(keyOf);
        setPicked(new Set(only && keys.includes(only) ? [only] : keys));
      })
      .catch((e: unknown) => {
        if (!cancelled) setError(e instanceof Error ? e.message : 'The labels could not be loaded.');
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const chosen = useMemo(() => (locations ?? []).filter((l) => picked.has(keyOf(l))), [locations, picked]);
  const toggle = (key: string) => setPicked((current) => {
    const next = new Set(current);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    return next;
  });

  return (
    <PageContainer>
      {printStyles}
      <PageHeader
        title="Print labels"
        subtitle="One label per box or binder. The phone app scans the code to show what is inside."
        actions={
          <>
            <Button component={Link} href="/shelves" variant="text" startIcon={<ArrowBackIcon />}>Back to Shelves</Button>
            <Button variant="contained" startIcon={<PrintOutlinedIcon />} onClick={() => window.print()} disabled={chosen.length === 0}>
              Print {chosen.length || ''} {chosen.length === 1 ? 'label' : 'labels'}
            </Button>
          </>
        }
      />

      {error && <Alert severity="error">{error}</Alert>}
      {!locations && !error && <Skeleton variant="rounded" height={160} aria-label="Loading labels" />}
      {locations && locations.length === 0 && (
        <Alert severity="info">There are no boxes or binders yet. Add one on the Shelves page first.</Alert>
      )}

      {locations && locations.length > 0 && (
        <>
          <Stack direction="row" spacing={1} alignItems="center" useFlexGap flexWrap="wrap" sx={{ mb: 2 }} role="group" aria-label="Labels to print">
            <Button size="small" onClick={() => setPicked(new Set(locations.map(keyOf)))}>All</Button>
            <Button size="small" onClick={() => setPicked(new Set())}>None</Button>
            {locations.map((location) => (
              <FormControlLabel
                key={keyOf(location)}
                control={<Checkbox size="small" checked={picked.has(keyOf(location))} onChange={() => toggle(keyOf(location))} />}
                label={`${location.storageType} ${location.storageId}`}
              />
            ))}
          </Stack>

          <Box
            id="label-sheet"
            sx={{ display: 'flex', flexWrap: 'wrap', gap: '6mm', p: 2, bgcolor: '#fff', color: '#000', borderRadius: 1 }}
          >
            {chosen.length === 0 && <Typography sx={{ color: '#555' }}>Tick the labels to print.</Typography>}
            {chosen.map((location) => (
              <Box
                key={keyOf(location)}
                data-label={keyOf(location)}
                sx={{
                  width: '62mm', display: 'flex', alignItems: 'center', gap: '3mm', p: '3mm',
                  border: '1px dashed #999', breakInside: 'avoid',
                }}
              >
                <LocationQr storageType={location.storageType} storageId={location.storageId} size={96} />
                <Box sx={{ minWidth: 0 }}>
                  <Typography sx={{ fontSize: '9pt', color: '#444', lineHeight: 1.2 }}>{location.storageType}</Typography>
                  <Typography sx={{ fontSize: '15pt', fontWeight: 700, lineHeight: 1.2, color: '#000' }}>{location.storageId}</Typography>
                  {location.name && (
                    <Typography sx={{ fontSize: '8pt', color: '#222', lineHeight: 1.2, overflowWrap: 'anywhere' }}>{location.name}</Typography>
                  )}
                </Box>
              </Box>
            ))}
          </Box>
        </>
      )}
    </PageContainer>
  );
}
