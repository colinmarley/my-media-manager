'use client';

import React, { useState } from 'react';
import PlayArrowIcon from '@mui/icons-material/PlayArrow';
import { Box, Typography } from '@mui/material';
import ExtrasReviewService from '@/service/library/ExtrasReviewService';
import { formatClock } from './ExtraPlayer';

// Matches services/contact_sheet.py: COLUMNS x ROWS frames, one every max(duration / 12, 1) seconds.
const SHEET_COLUMNS = 4;
const SHEET_ROWS = 3;

/** Where frame `k` of the sheet was taken, in seconds. */
export function frameTime(k: number, durationSeconds: number): number {
  const step = Math.max(durationSeconds / (SHEET_COLUMNS * SHEET_ROWS), 1);
  return Math.min(k * step, Math.max(0, durationSeconds - 1));
}

/**
 * Twelve frames spread over the file, so what it is can often be judged without playing it.
 * With a known length, each frame is also a button that plays the file from that point.
 */
export default function ContactSheet({ id, fileName, durationSeconds, onPlayFrom }: {
  id: string;
  fileName: string;
  durationSeconds: number | null;
  onPlayFrom: (seconds: number) => void;
}) {
  const [state, setState] = useState<'loading' | 'ready' | 'failed'>('loading');
  return (
    <Box sx={{ position: 'relative' }}>
      {state === 'loading' && (
        <Typography variant="caption" color="text.secondary">Reading frames from the file…</Typography>
      )}
      {state === 'failed' && (
        <Typography variant="caption" color="text.secondary">No frames could be read from this file.</Typography>
      )}
      {state !== 'failed' && (
        // eslint-disable-next-line @next/next/no-img-element -- made on demand by the backend, not a static asset
        <img
          src={ExtrasReviewService.contactSheetUrl(id)}
          alt={`Twelve frames from ${fileName}`}
          loading="lazy"
          onLoad={() => setState('ready')}
          onError={() => setState('failed')}
          // Kept in the layout while loading: a lazy image that is display:none is never fetched.
          style={{
            display: 'block', width: '100%', height: 'auto', borderRadius: 4,
            minHeight: state === 'ready' ? undefined : 1,
            opacity: state === 'ready' ? 1 : 0,
          }}
        />
      )}
      {state === 'ready' && durationSeconds ? (
        <Box
          sx={{
            position: 'absolute', inset: 0, display: 'grid',
            gridTemplateColumns: `repeat(${SHEET_COLUMNS}, 1fr)`, gridTemplateRows: `repeat(${SHEET_ROWS}, 1fr)`,
          }}
        >
          {Array.from({ length: SHEET_COLUMNS * SHEET_ROWS }, (_, k) => {
            const at = frameTime(k, durationSeconds);
            return (
              <Box
                key={k}
                component="button"
                type="button"
                aria-label={`Play from ${formatClock(at)}`}
                title={`Play from ${formatClock(at)}`}
                onClick={() => onPlayFrom(at)}
                sx={{
                  border: 0, p: 0, m: 0, background: 'transparent', cursor: 'pointer',
                  display: 'flex', alignItems: 'center', justifyContent: 'center',
                  color: 'common.white', opacity: 0, transition: 'opacity 120ms',
                  '&:hover, &:focus-visible': { opacity: 1, background: 'rgba(0,0,0,0.35)' },
                  '&:focus-visible': { outline: '2px solid', outlineColor: 'primary.main', outlineOffset: -2 },
                }}
              >
                <PlayArrowIcon fontSize="large" />
              </Box>
            );
          })}
        </Box>
      ) : null}
    </Box>
  );
}
