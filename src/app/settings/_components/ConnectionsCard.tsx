'use client';

import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Box, Button, Chip, CircularProgress, Paper, Stack, Typography,
} from '@mui/material';
import RefreshIcon from '@mui/icons-material/Refresh';
import {
  type ConnectionCheck, type ConnectionState, getConnections, statusTime,
} from '@/service/system/SystemStatusService';

const STATE_CHIP: Record<ConnectionState, { label: string; color: 'success' | 'error' | 'default' }> = {
  ok: { label: 'OK', color: 'success' },
  unreachable: { label: 'Not reachable', color: 'error' },
  not_configured: { label: 'Not set up', color: 'default' },
};

function ConnectionRow({ check }: { check: ConnectionCheck }) {
  const chip = STATE_CHIP[check.status] ?? STATE_CHIP.unreachable;
  // An earlier failure is still worth showing once the service is back.
  const earlierError = check.status === 'ok' && check.lastError ? check.lastError : null;
  return (
    <Box
      component="li"
      sx={{ listStyle: 'none', py: 1.5, borderTop: 1, borderColor: 'divider', '&:first-of-type': { borderTop: 0 } }}
      aria-label={check.label}
    >
      <Stack direction="row" spacing={1} alignItems="center" sx={{ flexWrap: 'wrap', rowGap: 0.5 }}>
        <Typography variant="body1" sx={{ fontWeight: 500, minWidth: 0, flex: '1 1 14rem' }}>{check.label}</Typography>
        <Chip size="small" label={chip.label} color={chip.color} variant={check.status === 'ok' ? 'filled' : 'outlined'} />
      </Stack>
      {check.detail && (
        <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5, overflowWrap: 'anywhere' }}>{check.detail}</Typography>
      )}
      {check.error && (
        <Typography variant="body2" color="error" sx={{ mt: 0.5, overflowWrap: 'anywhere' }}>{check.error}</Typography>
      )}
      <Typography variant="caption" color="text.secondary" component="p" sx={{ mt: 0.5 }}>
        Checked {statusTime(check.checkedAt)}
        {check.status !== 'ok' && check.lastOkAt ? ` · last worked ${statusTime(check.lastOkAt)}` : ''}
        {earlierError ? ` · last problem ${statusTime(check.lastErrorAt)}: ${earlierError}` : ''}
      </Typography>
    </Box>
  );
}

/** Everything outside the app it depends on, with a status for each and "Check again". */
export default function ConnectionsCard() {
  const [checks, setChecks] = useState<ConnectionCheck[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);

  const check = useCallback(async () => {
    setChecking(true);
    try {
      setChecks((await getConnections()).connections);
      setError(null);
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : 'The checks could not be run.');
    } finally {
      setChecking(false);
    }
  }, []);

  useEffect(() => {
    void check();
  }, [check]);

  const problems = (checks ?? []).filter((c) => c.status === 'unreachable').length;

  return (
    <Paper variant="outlined" sx={{ p: 2.5, mb: 3 }} id="connections">
      <Stack direction="row" spacing={2} alignItems="flex-start" justifyContent="space-between" sx={{ flexWrap: 'wrap', rowGap: 1 }}>
        <Box sx={{ minWidth: 0 }}>
          <Typography variant="h5" component="h2">Connections</Typography>
          <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5, maxWidth: '72ch' }}>
            The services and folders the app relies on. Keys and passwords are never shown here.
          </Typography>
        </Box>
        <Button
          variant="outlined"
          onClick={() => void check()}
          disabled={checking}
          startIcon={checking ? <CircularProgress size={16} /> : <RefreshIcon />}
        >
          {checking ? 'Checking…' : 'Check again'}
        </Button>
      </Stack>

      {error && <Alert severity="error" sx={{ mt: 2 }}>{error}</Alert>}
      {checks && problems > 0 && (
        <Alert severity="warning" sx={{ mt: 2 }}>
          {problems === 1 ? '1 connection is' : `${problems} connections are`} not working right now.
        </Alert>
      )}
      {!checks && !error && (
        <Typography variant="body2" color="text.secondary" sx={{ mt: 2 }}>Checking…</Typography>
      )}
      {checks && (
        <Box component="ul" sx={{ p: 0, m: 0, mt: 1 }} aria-label="Connections">
          {checks.map((c) => <ConnectionRow key={c.id} check={c} />)}
        </Box>
      )}
    </Paper>
  );
}
