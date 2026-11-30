'use client';

import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Box, Button, Chip, CircularProgress, Paper, Stack, Typography,
} from '@mui/material';
import RefreshIcon from '@mui/icons-material/Refresh';
import { type BackgroundJob, getBackgroundJobs, statusTime } from '@/service/system/SystemStatusService';

/** The one-word state of a job for its chip. */
export function jobState(job: BackgroundJob): { label: string; color: 'success' | 'error' | 'info' | 'default' } {
  if (job.running) return { label: 'Running', color: 'info' };
  if (job.result === 'failed') return { label: 'Failed', color: 'error' };
  if (job.result === 'ok') return { label: 'OK', color: 'success' };
  if (!job.enabled) return { label: 'Off', color: 'default' };
  if (job.result === 'stopped') return { label: 'Stopped', color: 'default' };
  return { label: 'Not run yet', color: 'default' };
}

function JobRow({ job }: { job: BackgroundJob }) {
  const state = jobState(job);
  return (
    <Box
      component="li"
      sx={{ listStyle: 'none', py: 1.5, borderTop: 1, borderColor: 'divider', '&:first-of-type': { borderTop: 0 } }}
      aria-label={job.label}
    >
      <Stack direction="row" spacing={1} alignItems="center" sx={{ flexWrap: 'wrap', rowGap: 0.5 }}>
        <Typography variant="body1" sx={{ fontWeight: 500, minWidth: 0, flex: '1 1 14rem' }}>{job.label}</Typography>
        <Chip size="small" label={state.label} color={state.color} variant={state.color === 'default' ? 'outlined' : 'filled'} />
      </Stack>
      <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>{job.description}</Typography>
      {job.note && <Typography variant="body2" sx={{ mt: 0.5 }}>{job.note}</Typography>}
      {job.summary && <Typography variant="body2" sx={{ mt: 0.5 }}>Last result: {job.summary}</Typography>}
      {job.lastError && (
        <Typography variant="body2" color="error" sx={{ mt: 0.5, overflowWrap: 'anywhere' }}>
          Last error ({statusTime(job.lastErrorAt)}): {job.lastError}
        </Typography>
      )}
      <Typography variant="caption" color="text.secondary" component="p" sx={{ mt: 0.5 }}>
        Last started {statusTime(job.lastStartedAt)} · last finished {statusTime(job.lastFinishedAt)}
      </Typography>
    </Box>
  );
}

/** What each background job did last. The server keeps this in memory: a restart clears it. */
export default function BackgroundJobsCard() {
  const [jobs, setJobs] = useState<BackgroundJob[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setJobs(await getBackgroundJobs());
      setError(null);
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : 'The job status could not be loaded.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <Paper variant="outlined" sx={{ p: 2.5, mb: 3 }} id="background-jobs">
      <Stack direction="row" spacing={2} alignItems="flex-start" justifyContent="space-between" sx={{ flexWrap: 'wrap', rowGap: 1 }}>
        <Box sx={{ minWidth: 0 }}>
          <Typography variant="h5" component="h2">Background jobs</Typography>
          <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5, maxWidth: '72ch' }}>
            What the server does on its own, and how it went last time. This history starts again when the
            server restarts.
          </Typography>
        </Box>
        <Button
          variant="outlined"
          onClick={() => void load()}
          disabled={loading}
          startIcon={loading ? <CircularProgress size={16} /> : <RefreshIcon />}
        >
          Refresh
        </Button>
      </Stack>
      {error && <Alert severity="error" sx={{ mt: 2 }}>{error}</Alert>}
      {jobs && (
        <Box component="ul" sx={{ p: 0, m: 0, mt: 1 }} aria-label="Background jobs">
          {jobs.map((job) => <JobRow key={job.id} job={job} />)}
        </Box>
      )}
    </Paper>
  );
}
