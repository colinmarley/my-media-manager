'use client';

import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Accordion,
  AccordionDetails,
  AccordionSummary,
  Alert,
  Box,
  Button,
  LinearProgress,
  List,
  ListItem,
  ListItemText,
  Paper,
  Typography,
} from '@mui/material';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import { episodesError, getSyncAllStatus, startSyncAll, SyncAllStatus } from '@/service/library/EpisodesService';

const POLL_MS = 2000;

const IssueList = ({ title, items }: { title: string; items: { seriesId: string; title: string; text: string }[] }) =>
  items.length === 0 ? null : (
    <Accordion disableGutters variant="outlined" sx={{ mt: 1 }}>
      <AccordionSummary expandIcon={<ExpandMoreIcon />}>
        <Typography variant="body2">{title} ({items.length})</Typography>
      </AccordionSummary>
      <AccordionDetails sx={{ p: 0 }}>
        <List dense aria-label={title}>
          {items.map((item, i) => (
            <ListItem key={`${item.seriesId}-${i}`}>
              <ListItemText primary={item.title} secondary={item.text} />
            </ListItem>
          ))}
        </List>
      </AccordionDetails>
    </Accordion>
  );

/**
 * Fetch the seasons and episodes of every series from TMDB in the background, with progress.
 * One series at a time; the title page has the same action for a single show.
 */
export default function EpisodesSettingsTab() {
  const [status, setStatus] = useState<SyncAllStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const poll = useCallback(async () => {
    try {
      const next = await getSyncAllStatus();
      setStatus(next);
      if (next.state === 'running') timer.current = setTimeout(() => void poll(), POLL_MS);
    } catch (err) {
      setError(episodesError(err, 'The progress could not be loaded.'));
    }
  }, []);

  useEffect(() => {
    void poll();
    return () => {
      if (timer.current) clearTimeout(timer.current);
    };
  }, [poll]);

  const start = async () => {
    setStarting(true);
    try {
      setStatus(await startSyncAll());
      setError(null);
      if (timer.current) clearTimeout(timer.current);
      timer.current = setTimeout(() => void poll(), POLL_MS);
    } catch (err) {
      setError(episodesError(err, 'Could not start fetching episodes.'));
      void poll();
    } finally {
      setStarting(false);
    }
  };

  const running = status?.state === 'running';
  const percent = status && status.total > 0 ? Math.round((status.done / status.total) * 100) : 0;

  return (
    <Paper variant="outlined" sx={{ p: 2.5 }}>
      <Typography variant="h5" component="h2">Episodes for all series</Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5, mb: 2, maxWidth: '72ch' }}>
        Fetch the seasons and episodes of every series from TMDB, so each show&apos;s Episodes tab can show which
        ones you have. It takes a few minutes and keeps going if you leave this page. Shows without a TMDB or IMDb
        ID are skipped.
      </Typography>

      {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}

      <Button variant="contained" onClick={() => void start()} disabled={running || starting}>
        {running ? 'Fetching…' : 'Fetch episodes for all series'}
      </Button>

      {status && status.state !== 'idle' && (
        <Box sx={{ mt: 2 }} aria-live="polite">
          {running ? (
            <>
              <LinearProgress
                variant={status.total > 0 ? 'determinate' : 'indeterminate'}
                value={percent}
                aria-label="Fetching episodes"
                sx={{ mb: 1 }}
              />
              <Typography variant="body2">
                {status.done} of {status.total} series{status.current ? ` · now: ${status.current}` : ''}
              </Typography>
            </>
          ) : status.state === 'failed' ? (
            <Alert severity="error">Fetching stopped: {status.error}</Alert>
          ) : (
            <Alert severity={status.failures.length > 0 ? 'warning' : 'success'}>
              Done. {status.synced} fetched, {status.skipped} skipped, {status.failed} failed
              {status.finishedAt ? ` (finished ${new Date(status.finishedAt).toLocaleString()})` : ''}.
            </Alert>
          )}
          <IssueList
            title="Problems"
            items={status.failures.map((f) => ({ seriesId: f.seriesId, title: f.title, text: f.error }))}
          />
          <IssueList
            title="Skipped"
            items={status.skips.map((s) => ({ seriesId: s.seriesId, title: s.title, text: s.message }))}
          />
        </Box>
      )}
    </Paper>
  );
}
