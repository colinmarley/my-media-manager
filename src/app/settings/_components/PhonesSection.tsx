'use client';
import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Box, Button, CircularProgress, Divider, Table, TableBody, TableCell, TableHead, TableRow, Typography,
} from '@mui/material';
import { api, apiErrorStatus } from '@/service/api/apiClient';
import ConfirmDialog from '@/components/ui/ConfirmDialog';

export interface SignedInPhone {
  id: string;
  deviceName: string | null;
  createdAt: string | null;
  lastUsedAt: string | null;
  expiresAt: string | null;
}

/** A day the way people read it; a dash when the backend has none. */
export function phoneDate(value: string | null): string {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleDateString();
}

export const phoneName = (phone: SignedInPhone) => phone.deviceName?.trim() || 'Unnamed phone';

type Pending = { kind: 'one'; phone: SignedInPhone } | { kind: 'all' } | null;

/** The phones signed in with the passphrase, and a way to sign them out. */
export default function PhonesSection() {
  const [phones, setPhones] = useState<SignedInPhone[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [pending, setPending] = useState<Pending>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setLoadError(null);
    try {
      setPhones(await api.get<SignedInPhone[]>('/auth/phones'));
    } catch {
      setLoadError('Could not load the phones. Check that the backend is running and try again.');
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const confirm = async () => {
    if (!pending) return;
    setBusy(true);
    setActionError(null);
    setNotice(null);
    try {
      if (pending.kind === 'one') {
        await api.delete(`/auth/phones/${encodeURIComponent(pending.phone.id)}`);
        setNotice(`${phoneName(pending.phone)} is signed out.`);
      } else {
        await api.delete('/auth/phones');
        setNotice('Every phone is signed out.');
      }
    } catch (err) {
      setActionError(
        apiErrorStatus(err) === 404
          ? 'That phone was already signed out. The list is up to date now.'
          : 'Could not remove the phone. Try again.',
      );
    } finally {
      setBusy(false);
      setPending(null);
      await load();
    }
  };

  return (
    <Box sx={{ mt: 5 }}>
      <Divider sx={{ mb: 3 }} />
      <Typography variant="subtitle1" fontWeight={600} gutterBottom>Phones signed in</Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
        Phones that signed in with the passphrase. A removed phone is asked to sign in again the next time it is
        used.
      </Typography>

      {loadError && (
        <Alert severity="error" sx={{ mb: 2 }} action={<Button color="inherit" size="small" onClick={() => void load()}>Retry</Button>}>
          {loadError}
        </Alert>
      )}
      {actionError && <Alert severity="error" sx={{ mb: 2 }}>{actionError}</Alert>}
      {notice && <Alert severity="success" sx={{ mb: 2 }}>{notice}</Alert>}

      {phones === null && !loadError && <CircularProgress size={20} aria-label="Loading phones" />}

      {phones !== null && phones.length === 0 && (
        <Typography variant="body2" color="text.secondary">No phones are signed in.</Typography>
      )}

      {phones !== null && phones.length > 0 && (
        <>
          <Table size="small" aria-label="Phones signed in">
            <TableHead>
              <TableRow>
                <TableCell>Phone</TableCell>
                <TableCell>Signed in</TableCell>
                <TableCell>Last used</TableCell>
                <TableCell>Sign-in ends</TableCell>
                <TableCell />
              </TableRow>
            </TableHead>
            <TableBody>
              {phones.map((phone) => (
                <TableRow key={phone.id}>
                  <TableCell>{phoneName(phone)}</TableCell>
                  <TableCell>{phoneDate(phone.createdAt)}</TableCell>
                  <TableCell>{phoneDate(phone.lastUsedAt)}</TableCell>
                  <TableCell>{phoneDate(phone.expiresAt)}</TableCell>
                  <TableCell align="right">
                    <Button
                      size="small" color="error"
                      aria-label={`Remove ${phoneName(phone)}`}
                      onClick={() => setPending({ kind: 'one', phone })}
                    >
                      Remove
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <Box sx={{ mt: 2 }}>
            <Button variant="outlined" color="error" onClick={() => setPending({ kind: 'all' })}>
              Remove all phones
            </Button>
          </Box>
        </>
      )}

      <ConfirmDialog
        open={pending !== null}
        title={pending?.kind === 'all' ? 'Remove all phones?' : `Remove ${pending?.kind === 'one' ? phoneName(pending.phone) : ''}?`}
        description={
          pending?.kind === 'all'
            ? 'Every phone is signed out and asked for the passphrase the next time it is used. This browser stays signed in.'
            : 'This phone is signed out and asked for the passphrase the next time it is used.'
        }
        confirmLabel={pending?.kind === 'all' ? 'Remove all phones' : 'Remove'}
        destructive
        busy={busy}
        onConfirm={() => void confirm()}
        onClose={() => setPending(null)}
      />
    </Box>
  );
}
