'use client';
import React, { useState } from 'react';
import { Alert, Box, Button, CircularProgress, Stack, TextField, Typography } from '@mui/material';
import { api, apiErrorStatus } from '@/service/api/apiClient';

export const MIN_PASSPHRASE_LENGTH = 8;

/** What is wrong with the form, or null when it can be sent. */
export function passphraseFormError(current: string, next: string, confirm: string): string | null {
  if (!current) return 'Enter your current passphrase.';
  if (next.trim().length < MIN_PASSPHRASE_LENGTH) {
    return `The new passphrase needs at least ${MIN_PASSPHRASE_LENGTH} characters.`;
  }
  if (next !== confirm) return 'The two new passphrases do not match.';
  if (next === current) return 'The new passphrase is the same as the current one.';
  return null;
}

/** Change the single passphrase that signs everyone in to this app. */
export default function SecurityTab() {
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [confirm, setConfirm] = useState('');
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    setSaved(false);
    const problem = passphraseFormError(current, next, confirm);
    if (problem) {
      setError(problem);
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await api.post('/auth/change-password', { currentPassword: current, newPassword: next });
      setSaved(true);
      setCurrent('');
      setNext('');
      setConfirm('');
    } catch (err) {
      const status = apiErrorStatus(err);
      if (status === 401) setError('The current passphrase is not correct.');
      else if (status === 400) setError(`The new passphrase needs at least ${MIN_PASSPHRASE_LENGTH} characters.`);
      else setError('Could not change the passphrase. Check that the backend is running and try again.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <Box component="form" onSubmit={handleSubmit} sx={{ maxWidth: 480 }} noValidate>
      <Typography variant="subtitle1" fontWeight={600} gutterBottom>Passphrase</Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 3 }}>
        One passphrase signs in to this app, in the browser and on the phone. Changing it signs out
        every other browser. Phones stay signed in until their sign-in ends or you remove them below.
      </Typography>

      {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}
      {saved && <Alert severity="success" sx={{ mb: 2 }}>Passphrase changed. Use the new one next time you sign in.</Alert>}

      <Stack spacing={2}>
        <TextField
          label="Current passphrase" type="password" size="small" fullWidth
          autoComplete="current-password" value={current}
          onChange={(e) => setCurrent(e.target.value)}
        />
        <TextField
          label="New passphrase" type="password" size="small" fullWidth
          autoComplete="new-password" value={next}
          onChange={(e) => setNext(e.target.value)}
          helperText={`At least ${MIN_PASSPHRASE_LENGTH} characters.`}
        />
        <TextField
          label="New passphrase again" type="password" size="small" fullWidth
          autoComplete="new-password" value={confirm}
          onChange={(e) => setConfirm(e.target.value)}
        />
        <Box>
          <Button
            type="submit" variant="contained" disabled={saving}
            startIcon={saving ? <CircularProgress size={16} color="inherit" /> : undefined}
          >
            Change passphrase
          </Button>
        </Box>
      </Stack>
    </Box>
  );
}
