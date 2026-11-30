'use client';

import React, { useCallback, useEffect, useState } from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { Alert, Box, Button, Chip, CircularProgress, Paper, Stack, Typography } from '@mui/material';
import { PageContainer, PageHeader } from '@/components/ui/PageHeader';
import { api, apiErrorStatus } from '@/service/api/apiClient';
import { packagingLabel, plural } from '@/service/catalog/ReleaseCoverageService';
import { CatalogRelease } from '@/types/catalog/Disc.type';
import SuggestedFilesPanel from '../../_components/SuggestedFilesPanel';

/**
 * One box set, case or disc: its discs, what it should give you, and the
 * library files that probably came from it, ready to link.
 * (A static segment, so /discs/sets/x wins over /discs/[type]/[id].)
 */
export default function ReleasePage() {
  const params = useParams<{ id: string }>();
  const id = params.id;
  const [release, setRelease] = useState<CatalogRelease | null>(null);
  const [state, setState] = useState<'loading' | 'ready' | 'missing' | 'error'>('loading');
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    try {
      setRelease(await api.get<CatalogRelease>(`/api/catalog/releases/${encodeURIComponent(id)}`));
      setState('ready');
    } catch (e) {
      if (apiErrorStatus(e) === 404) {
        setState('missing');
      } else {
        setError(e instanceof Error ? e.message : '');
        setState((s) => (s === 'ready' ? s : 'error'));
      }
    }
  }, [id]);

  useEffect(() => { void load(); }, [load]);

  if (state === 'loading') return <Box sx={{ p: 3 }}><CircularProgress size={24} /></Box>;
  if (state === 'error') {
    return (
      <PageContainer>
        <Alert severity="error" action={<Button color="inherit" size="small" onClick={() => void load()}>Retry</Button>}>
          This box set could not be loaded. {error}
        </Alert>
      </PageContainer>
    );
  }
  if (state === 'missing' || !release) {
    return (
      <PageContainer>
        <Alert severity="warning" action={<Button component={Link} href="/discs?tab=sets" color="inherit" size="small">Back to the list</Button>}>
          This box set or disc could not be found.
        </Alert>
      </PageContainer>
    );
  }

  const discs = [...(release.discs ?? [])].sort((a, b) => (a.discNumber ?? 999) - (b.discNumber ?? 999));
  const kind = packagingLabel(release.packaging);
  const subtitle = [kind, release.edition, plural(discs.length, 'disc')
    + (release.expectedDiscCount && release.expectedDiscCount > discs.length ? ` of ${release.expectedDiscCount}` : '')]
    .filter(Boolean).join(' · ');

  return (
    <PageContainer maxWidth={1100}>
      <PageHeader
        title={release.title}
        subtitle={subtitle}
        actions={<Button component={Link} href="/discs?tab=sets">All box sets</Button>}
      />

      {discs.length > 0 && (
        <Paper variant="outlined" sx={{ p: 2, mb: 3 }}>
          <Typography variant="subtitle2" sx={{ mb: 1 }}>Discs</Typography>
          <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
            {discs.map((d) => (
              <Chip
                key={d.id} component={Link} href={`/discs/discs/${d.id}`} clickable size="small" variant="outlined"
                label={`${d.discNumber != null ? `Disc ${d.discNumber}` : d.title}${d.format ? ` (${d.format})` : ''}: ${d.linkedFileCount ? plural(d.linkedFileCount, 'file') : 'not ripped'}`}
              />
            ))}
          </Stack>
        </Paper>
      )}

      <Paper variant="outlined" sx={{ p: 2 }}>
        <SuggestedFilesPanel
          releaseId={release.id}
          releaseTitle={release.title}
          discs={discs.map((d) => ({ id: d.id, title: d.title, discNumber: d.discNumber, format: d.format }))}
          onLinked={() => void load()}
        />
      </Paper>
    </PageContainer>
  );
}
