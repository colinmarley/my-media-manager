'use client';

import React, { useCallback, useEffect, useState } from 'react';
import { Alert, AlertTitle, Box, Button, Collapse, Typography } from '@mui/material';
import IngressAutomationService, { MissingQueueFiles } from '@/service/ingress/IngressAutomationService';
import ConfirmDialog from '@/components/ui/ConfirmDialog';

const PREVIEW_COUNT = 8;

export function missingFilesHeadline(total: number): string {
  return total === 1
    ? '1 file is no longer in the ingest folder'
    : `${total} files are no longer in the ingest folder`;
}

type Props = {
  /** Called after rows were cleared or re-checked, so the list underneath can reload. */
  onChanged?: () => void;
};

/**
 * Files that were waiting here but have since been moved or deleted outside the app.
 * They are kept out of the list and shown as one line with one button to clear them.
 */
const IngressMissingFilesBanner: React.FC<Props> = ({ onChanged }) => {
  const [missing, setMissing] = useState<MissingQueueFiles | null>(null);
  const [expanded, setExpanded] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setMissing(await IngressAutomationService.getMissingFiles(PREVIEW_COUNT));
    } catch {
      // The banner is extra information: a failed load leaves the Inbox usable.
      setMissing(null);
    }
  }, []);

  // Show what the last check found at once, then look at the disk again: a file moved
  // away a minute ago should not wait for the server's timer.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      await load();
      try {
        const summary = await IngressAutomationService.checkMissingFiles(true);
        if (cancelled || !((summary?.marked || 0) + (summary?.restored || 0))) return;
        await load();
        onChanged?.();
      } catch {
        // The timer on the server will catch up.
      }
    })();
    return () => {
      cancelled = true;
    };
    // Runs once per mount; onChanged is the page's reload callback.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [load]);

  const run = async (action: () => Promise<unknown>, failure: string) => {
    setBusy(true);
    setError(null);
    try {
      await action();
      await load();
      onChanged?.();
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : failure);
    } finally {
      setBusy(false);
      setConfirming(false);
    }
  };

  if (!missing || missing.total === 0) {
    return error ? <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert> : null;
  }

  const hidden = missing.total - missing.items.length;

  return (
    <>
      <Alert
        severity="warning"
        sx={{ mb: 2 }}
        action={(
          <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', justifyContent: 'flex-end' }}>
            <Button color="inherit" size="small" onClick={() => setExpanded((open) => !open)}>
              {expanded ? 'Hide' : 'Show'}
            </Button>
            <Button
              color="inherit" size="small" disabled={busy}
              onClick={() => run(() => IngressAutomationService.checkMissingFiles(), 'Could not check the ingest folder.')}
            >
              Check again
            </Button>
            <Button color="inherit" size="small" variant="outlined" disabled={busy} onClick={() => setConfirming(true)}>
              Clear all
            </Button>
          </Box>
        )}
      >
        <AlertTitle>{missingFilesHeadline(missing.total)}</AlertTitle>
        They were moved or deleted outside this app, so there is nothing left to review. Clearing
        removes them from this list; no file is touched.
        {error && <Typography variant="body2" color="error" sx={{ mt: 1 }}>{error}</Typography>}
        <Collapse in={expanded} unmountOnExit>
          <Box component="ul" sx={{ mt: 1, mb: 0, pl: 2 }}>
            {missing.items.map((item) => (
              <Typography component="li" variant="caption" key={item.id} sx={{ wordBreak: 'break-all' }}>
                {item.file_path}
              </Typography>
            ))}
            {hidden > 0 && (
              <Typography component="li" variant="caption" color="text.secondary">and {hidden} more</Typography>
            )}
          </Box>
        </Collapse>
      </Alert>

      <ConfirmDialog
        open={confirming}
        title="Clear the files that are gone?"
        description={`${missingFilesHeadline(missing.total)}. They will be removed from this list. No file is moved or deleted.`}
        confirmLabel={`Clear ${missing.total}`}
        busy={busy}
        onClose={() => setConfirming(false)}
        onConfirm={() => run(() => IngressAutomationService.clearMissingFiles(), 'Could not clear the list.')}
      />
    </>
  );
};

export default IngressMissingFilesBanner;
