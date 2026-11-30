'use client';

import React, { useState } from 'react';
import Link from 'next/link';
import { Box, Button, Collapse, List, ListItem, Paper, Stack, Typography } from '@mui/material';
import { CheckCircle, HourglassEmptyOutlined, RadioButtonUnchecked, TaskAltOutlined } from '@mui/icons-material';
import useAsyncResource from '@/hooks/home/useAsyncResource';
import useRipperJobsStore from '@/store/useRipperJobsStore';
import { getSetupState, setChecklistDismissed } from '@/service/system/SystemStatusService';
import { buildSetupChecklist, type SetupStep } from '@/service/home/setupChecklistModel';
import { useNotify } from '@/context/NotificationContext';
import { status as statusColors, text } from '@/theme/tokens';

export interface SetupChecklistProps {
  /** Home's own watcher status and collection totals (already loaded for the page). */
  watcherRunning: boolean | null;
  watcherLoading: boolean;
  discCount: number | null;
  statsLoading: boolean;
}

function StepIcon({ step }: { step: SetupStep }) {
  if (step.state === 'done') return <CheckCircle fontSize="small" sx={{ color: statusColors.success.fg }} aria-hidden />;
  if (step.state === 'unknown') return <HourglassEmptyOutlined fontSize="small" sx={{ color: text.disabled }} aria-hidden />;
  return <RadioButtonUnchecked fontSize="small" sx={{ color: text.secondary }} aria-hidden />;
}

const STATE_WORDS = { done: 'Done', todo: 'Not done yet', unknown: 'Checking' } as const;

function StepList({ steps }: { steps: SetupStep[] }) {
  return (
    <List dense disablePadding aria-label="Setup steps">
      {steps.map((step) => (
        <ListItem key={step.id} disableGutters sx={{ alignItems: 'flex-start', py: 0.75, gap: 1.5 }} data-step={step.id} data-state={step.state}>
          <Box sx={{ pt: 0.25 }}><StepIcon step={step} /></Box>
          <Box sx={{ flex: 1, minWidth: 0 }}>
            <Typography variant="body2" sx={{ fontWeight: 500, color: step.state === 'done' ? text.secondary : text.primary }}>
              {step.label}
              <Box component="span" sx={{ position: 'absolute', width: '1px', height: '1px', overflow: 'hidden', clip: 'rect(0 0 0 0)' }}>
                {` (${STATE_WORDS[step.state]})`}
              </Box>
            </Typography>
            {step.state !== 'done' && (
              <Typography variant="caption" color="text.secondary" sx={{ display: 'block' }}>{step.hint}</Typography>
            )}
          </Box>
          {step.state !== 'done' && (
            <Button size="small" component={Link} href={step.href} sx={{ flexShrink: 0 }}>
              {step.action}
            </Button>
          )}
        </ListItem>
      ))}
    </List>
  );
}

/**
 * "Get set up": what is left before the app works end to end. Shows nothing until the server's
 * answer and the page's own watcher and totals are in, so it never flashes "nothing done".
 * Once every step is done it shrinks to one line that can be put away for good (saved on the
 * server, so it stays away in every browser).
 */
export default function SetupChecklist({ watcherRunning, watcherLoading, discCount, statsLoading }: SetupChecklistProps) {
  const notify = useNotify();
  const setup = useAsyncResource(getSetupState);
  const ripper = useRipperJobsStore();
  const [hidden, setHidden] = useState(false);
  const [showSteps, setShowSteps] = useState(false);
  const [saving, setSaving] = useState(false);

  // An older server without the route, or a failed load: no card rather than a wrong one.
  if (setup.loading || setup.error || !setup.data || watcherLoading || statsLoading) return null;
  if (setup.data.checklistDismissed || hidden) return null;

  const checklist = buildSetupChecklist({
    setup: setup.data,
    watcherRunning,
    discCount,
    ripper: { checked: ripper.checked, reachable: ripper.jobs !== null },
  });
  if (!checklist) return null;

  const dismiss = async () => {
    setSaving(true);
    try {
      await setChecklistDismissed(true);
      setHidden(true);
    } catch (err) {
      notify(err instanceof Error && err.message ? `Could not put the checklist away: ${err.message}` : 'Could not put the checklist away.', 'error');
    } finally {
      setSaving(false);
    }
  };

  if (checklist.complete) {
    return (
      <Paper variant="outlined" component="section" aria-label="Setup" sx={{ px: 2, py: 1, mb: 4 }}>
        <Stack direction="row" spacing={1.5} alignItems="center" sx={{ flexWrap: 'wrap', rowGap: 0.5 }}>
          <TaskAltOutlined fontSize="small" sx={{ color: statusColors.success.fg }} aria-hidden />
          <Typography variant="body2" sx={{ flex: 1, minWidth: 0 }}>Setup is complete: every step is done.</Typography>
          <Button size="small" onClick={() => setShowSteps((open) => !open)} aria-expanded={showSteps}>
            {showSteps ? 'Hide steps' : 'Show steps'}
          </Button>
          <Button size="small" onClick={() => void dismiss()} disabled={saving}>Dismiss</Button>
        </Stack>
        <Collapse in={showSteps} unmountOnExit>
          <Box sx={{ pt: 1 }}><StepList steps={checklist.steps} /></Box>
        </Collapse>
      </Paper>
    );
  }

  return (
    <Paper variant="outlined" component="section" aria-labelledby="home-setup" sx={{ p: 2, mb: 4 }}>
      <Stack direction="row" spacing={1} alignItems="baseline" justifyContent="space-between" sx={{ mb: 0.5, flexWrap: 'wrap' }}>
        <Typography id="home-setup" variant="h5" component="h2">Get set up</Typography>
        <Typography variant="body2" color="text.secondary">
          {checklist.done} of {checklist.total} done
        </Typography>
      </Stack>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
        The steps to a working Media Manager. Each one ticks itself once it is done.
      </Typography>
      <StepList steps={checklist.steps} />
    </Paper>
  );
}
