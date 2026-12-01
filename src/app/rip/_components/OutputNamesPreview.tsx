'use client';

import React, { useEffect, useState } from 'react';
import { CircularProgress, Paper, Stack, Typography } from '@mui/material';
import { DiscRipperService } from '@/service/disc-ripper/DiscRipperService';
import type { NamingPreview, StartJobRequest } from '@/types/disc-ripper/DiscRipper.type';

/** How long the form must stay unchanged before the ripper is asked again. */
export const NAMING_PREVIEW_DEBOUNCE_MS = 400;

export interface NamingPreviewState {
  preview: NamingPreview | null;
  loading: boolean;
  /** The ripper did not answer, or is a build without the naming preview. */
  unavailable: boolean;
}

const EMPTY: NamingPreviewState = { preview: null, loading: false, unavailable: false };

/**
 * The names the ripper would deliver `request` under, asked of the ripper
 * itself once the request has stopped changing. A newer request cancels the
 * one in flight, so a slow answer for an old form never replaces a newer one.
 */
export function useNamingPreview(request: StartJobRequest | null): NamingPreviewState {
  const key = request ? JSON.stringify(request) : '';
  const [state, setState] = useState<NamingPreviewState>(EMPTY);

  useEffect(() => {
    if (!key) { setState(EMPTY); return; }
    const controller = new AbortController();
    setState((s) => ({ ...s, loading: true }));
    const timer = setTimeout(async () => {
      try {
        const preview = await DiscRipperService.previewNames(JSON.parse(key) as StartJobRequest, controller.signal);
        if (controller.signal.aborted) return;
        setState(preview ? { preview, loading: false, unavailable: false } : { ...EMPTY, unavailable: true });
      } catch {
        if (controller.signal.aborted) return;
        setState({ ...EMPTY, unavailable: true });
      }
    }, NAMING_PREVIEW_DEBOUNCE_MS);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [key]);

  return state;
}

const mono = { fontFamily: 'monospace', color: 'text.secondary', wordBreak: 'break-all' } as const;

/** The folder and files a rip would deliver, as the ripper names them. Never blocks starting it. */
export default function OutputNamesPreview({
  request,
  mediaType,
}: {
  /** The request Start Rip would send; null when there is nothing to name yet. */
  request: StartJobRequest | null;
  mediaType: 'movie' | 'show';
}) {
  const { preview, loading, unavailable } = useNamingPreview(request);
  if (!request) return null;
  const count = preview?.files.length ?? request.mkv_title_indices.length;
  const folder = preview ? [preview.folder, preview.season_folder].filter(Boolean).join('/') : '';

  return (
    <Paper variant="outlined" sx={{ p: 2, mb: 2 }}>
      <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 1 }}>
        <Typography variant="subtitle2">
          File{count !== 1 ? 's' : ''} the ripper will deliver
        </Typography>
        {loading && <CircularProgress size={12} aria-label="Updating the names" />}
      </Stack>
      <Typography variant="caption" color="text.secondary" component="p" sx={{ mb: 1 }}>
        These are the names in the ingest folder. The library renames
        {mediaType === 'show' ? ' episodes' : ' the film'} when it files them
        {mediaType === 'show' ? ' (“Title (Year) [imdbid-…] S01E01 Episode Name.mkv”)' : ''}, and extras
        wait in Extras Review, where their type and final name are confirmed.
      </Typography>

      {unavailable && (
        <Typography variant="caption" color="text.secondary" component="p">
          Preview unavailable: the disc ripper did not answer, or its version cannot preview names.
          You can still start the rip; the ripper names the files when it delivers them.
        </Typography>
      )}

      {!unavailable && !preview && loading && (
        <Typography variant="caption" color="text.secondary" component="p">Working out the names…</Typography>
      )}

      {preview && (
        <Stack spacing={0.5}>
          <Typography variant="caption" sx={mono}>{folder}/</Typography>
          {preview.files.map((file, i) => (
            <Typography key={i} variant="caption" sx={{ ...mono, pl: 2 }}>
              {file.name}
            </Typography>
          ))}
          {preview.problems.map((problem) => (
            <Typography key={problem} variant="caption" color="warning.main" component="p">
              {problem}
            </Typography>
          ))}
        </Stack>
      )}
    </Paper>
  );
}
