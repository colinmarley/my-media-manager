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
  Link,
  List,
  ListItem,
  ListItemText,
  Paper,
  Stack,
  TextField,
  Typography,
} from '@mui/material';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import { episodesError } from '@/service/library/EpisodesService';
import {
  candidateLabel,
  chooseTmdbId,
  getTmdbIdResults,
  getTmdbIdsPreview,
  getTmdbIdsRun,
  methodLabel,
  previewSummary,
  runSummary,
  startTmdbIdsRun,
  stopTmdbIdsRun,
  tmdbUrl,
  type TmdbIdResult,
  type TmdbIdResults,
  type TmdbIdsPreview,
  type TmdbIdsRun,
} from '@/service/library/TmdbIdsService';

const POLL_MS = 2000;

const yearText = (year: number | null) => (year ? ` (${year})` : '');

/** One title left for a person: its candidates to pick from, or an ID to type. */
function UndecidedTitle({ result, onSaved }: { result: TmdbIdResult; onSaved: () => void }) {
  const [typed, setTyped] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const save = async (tmdbId: string) => {
    setSaving(true);
    setError(null);
    try {
      await chooseTmdbId(result, tmdbId);
      onSaved();
    } catch (err) {
      setError(episodesError(err, 'The TMDB ID could not be saved.'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Box component="li" sx={{ listStyle: 'none', py: 1.5, borderTop: 1, borderColor: 'divider' }} aria-label={result.title}>
      <Typography variant="body1" sx={{ fontWeight: 500 }}>
        {result.title}{yearText(result.year)}
        <Typography component="span" variant="caption" color="text.secondary"> · {result.kind === 'series' ? 'Series' : 'Movie'}</Typography>
      </Typography>
      {result.reason && <Typography variant="body2" color="text.secondary">{result.reason}</Typography>}
      {error && <Alert severity="error" sx={{ mt: 1 }}>{error}</Alert>}
      {result.candidates.length > 0 && (
        <List dense aria-label={`Candidates for ${result.title}`} sx={{ py: 0 }}>
          {result.candidates.map((candidate) => (
            <ListItem
              key={candidate.tmdbId}
              disableGutters
              secondaryAction={(
                <Button size="small" variant="outlined" disabled={saving} onClick={() => void save(candidate.tmdbId)}
                  aria-label={`Use ${candidateLabel(candidate)} for ${result.title}`}>
                  Use this
                </Button>
              )}
              sx={{ pr: 12 }}
            >
              <ListItemText
                primary={(
                  <>
                    {candidateLabel(candidate)}{' '}
                    <Link href={tmdbUrl(result.kind, candidate.tmdbId)} target="_blank" rel="noopener noreferrer" variant="caption">
                      TMDB {candidate.tmdbId}
                    </Link>
                  </>
                )}
                secondary={candidate.overview}
                secondaryTypographyProps={{ sx: { display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' } }}
              />
            </ListItem>
          ))}
        </List>
      )}
      <Stack direction="row" spacing={1} sx={{ mt: 1 }} component="form"
        onSubmit={(event: React.FormEvent) => { event.preventDefault(); if (typed.trim()) void save(typed); }}>
        <TextField
          size="small" label="TMDB ID" value={typed} onChange={(e) => setTyped(e.target.value)}
          inputProps={{ inputMode: 'numeric', 'aria-label': `TMDB ID for ${result.title}` }}
          sx={{ width: 160 }}
        />
        <Button type="submit" variant="text" disabled={saving || !typed.trim()}>Save</Button>
      </Stack>
    </Box>
  );
}

/**
 * Fill in the TMDB ID of movies and series that have none, in the background, with a
 * count first, progress, a stop button, and a review of what was filled in and what
 * was left for a person.
 */
export default function TmdbIdsSettingsSection() {
  const [preview, setPreview] = useState<TmdbIdsPreview | null>(null);
  const [run, setRun] = useState<TmdbIdsRun | null>(null);
  const [results, setResults] = useState<TmdbIdResults | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const refresh = useCallback(async () => {
    try {
      const [nextPreview, nextResults] = await Promise.all([getTmdbIdsPreview(), getTmdbIdResults()]);
      setPreview(nextPreview);
      setResults(nextResults);
    } catch (err) {
      setError(episodesError(err, 'The missing TMDB IDs could not be counted.'));
    }
  }, []);

  const poll = useCallback(async () => {
    try {
      const next = await getTmdbIdsRun();
      setRun(next);
      if (next.state === 'running') {
        timer.current = setTimeout(() => void poll(), POLL_MS);
      } else {
        void refresh();
      }
    } catch (err) {
      setError(episodesError(err, 'The progress could not be loaded.'));
    }
  }, [refresh]);

  useEffect(() => {
    void poll();
    return () => {
      if (timer.current) clearTimeout(timer.current);
    };
  }, [poll]);

  const start = async (retry = false) => {
    setStarting(true);
    try {
      setRun(await startTmdbIdsRun(retry));
      setError(null);
      if (timer.current) clearTimeout(timer.current);
      timer.current = setTimeout(() => void poll(), POLL_MS);
    } catch (err) {
      setError(episodesError(err, 'Could not start filling in TMDB IDs.'));
      void poll();
    } finally {
      setStarting(false);
    }
  };

  const stop = async () => {
    try {
      setRun(await stopTmdbIdsRun());
    } catch (err) {
      setError(episodesError(err, 'Could not stop the run.'));
    }
  };

  const running = run?.state === 'running';
  const percent = run && run.total > 0 ? Math.round((run.done / run.total) * 100) : 0;
  const noKey = preview?.tmdbConfigured === false;

  return (
    <Paper variant="outlined" sx={{ p: 2.5, mb: 3 }}>
      <Typography variant="h5" component="h2">Missing TMDB IDs</Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5, mb: 2, maxWidth: '72ch' }}>
        Without a TMDB ID a title gets no artwork or episode data and is matched less well. This looks each one
        up: by its IMDb ID, or by title and year when exactly one TMDB entry has both. Anything less certain is left
        for you below. A TMDB ID a title already has is never changed. It keeps going if you leave this page.
      </Typography>

      {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}
      {noKey && <Alert severity="info" sx={{ mb: 2 }}>No TMDB key is set on the server, so TMDB IDs cannot be looked up.</Alert>}
      {preview && <Typography variant="body2" sx={{ mb: 2 }}>{previewSummary(preview)}</Typography>}

      <Stack direction="row" spacing={1} sx={{ flexWrap: 'wrap', rowGap: 1 }}>
        <Button
          variant="contained"
          onClick={() => void start(false)}
          disabled={running || starting || noKey || !preview || preview.toCheck === 0}
        >
          {running ? 'Filling in…' : 'Fill in TMDB IDs'}
        </Button>
        {running && <Button variant="outlined" color="inherit" onClick={() => void stop()}>Stop</Button>}
        {!running && (preview?.leftForPerson ?? 0) > 0 && (
          <Button variant="text" onClick={() => void start(true)} disabled={starting || noKey}>
            Look up the undecided ones again
          </Button>
        )}
      </Stack>

      {run && run.state !== 'idle' && (
        <Box sx={{ mt: 2 }} aria-live="polite">
          {running ? (
            <>
              <LinearProgress
                variant={run.total > 0 ? 'determinate' : 'indeterminate'}
                value={percent}
                aria-label="Filling in TMDB IDs"
                sx={{ mb: 1 }}
              />
              <Typography variant="body2">
                {runSummary(run)}{run.current ? ` Now: ${run.current}` : ''}
              </Typography>
            </>
          ) : run.state === 'failed' ? (
            <Alert severity="error">Stopped with a problem: {run.error}</Alert>
          ) : (
            <Alert severity={run.state === 'stopped' ? 'info' : 'success'}>
              {run.state === 'stopped' ? 'Stopped. ' : 'Done. '}{runSummary(run)}
            </Alert>
          )}
        </Box>
      )}

      {results && results.forPerson.length > 0 && (
        <Accordion disableGutters variant="outlined" sx={{ mt: 2 }} defaultExpanded>
          <AccordionSummary expandIcon={<ExpandMoreIcon />}>
            <Typography variant="body2">Left for you ({results.forPerson.length})</Typography>
          </AccordionSummary>
          <AccordionDetails sx={{ pt: 0 }}>
            <Typography variant="body2" color="text.secondary">
              Pick the right TMDB entry, or type its ID (the number in its themoviedb.org address).
            </Typography>
            <Box component="ul" sx={{ p: 0, m: 0 }} aria-label="Left for you">
              {results.forPerson.map((result) => (
                <UndecidedTitle key={`${result.kind}:${result.id}`} result={result} onSaved={() => void refresh()} />
              ))}
            </Box>
          </AccordionDetails>
        </Accordion>
      )}

      {results && results.saved.length > 0 && (
        <Accordion disableGutters variant="outlined" sx={{ mt: 1 }}>
          <AccordionSummary expandIcon={<ExpandMoreIcon />}>
            <Typography variant="body2">Filled in ({results.saved.length})</Typography>
          </AccordionSummary>
          <AccordionDetails sx={{ p: 0 }}>
            <List dense aria-label="Filled in">
              {results.saved.map((result) => (
                <ListItem key={`${result.kind}:${result.id}`}>
                  <ListItemText
                    primary={`${result.title}${yearText(result.year)}`}
                    secondary={(
                      <>
                        <Link href={tmdbUrl(result.kind, result.tmdbId ?? '')} target="_blank" rel="noopener noreferrer">
                          TMDB {result.tmdbId}
                        </Link>
                        {methodLabel(result) ? ` · ${methodLabel(result)}` : ''}
                      </>
                    )}
                  />
                </ListItem>
              ))}
            </List>
          </AccordionDetails>
        </Accordion>
      )}

      {results && results.other.length > 0 && (
        <Accordion disableGutters variant="outlined" sx={{ mt: 1 }}>
          <AccordionSummary expandIcon={<ExpandMoreIcon />}>
            <Typography variant="body2">Not changed ({results.other.length})</Typography>
          </AccordionSummary>
          <AccordionDetails sx={{ p: 0 }}>
            <List dense aria-label="Not changed">
              {results.other.map((result) => (
                <ListItem key={`${result.kind}:${result.id}`}>
                  <ListItemText primary={`${result.title}${yearText(result.year)}`} secondary={result.reason} />
                </ListItem>
              ))}
            </List>
          </AccordionDetails>
        </Accordion>
      )}
    </Paper>
  );
}
