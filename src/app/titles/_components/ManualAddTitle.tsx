'use client';

import React, { useEffect, useState } from 'react';
import { Alert, Box, Button, CircularProgress, FormControl, InputLabel, MenuItem, Select, Stack, TextField, Typography } from '@mui/material';
import { ManualTitleKind, saveManualTitle } from '@/service/library/LibraryMetadataImportService';

/** The choices, in the order of the tabs on the Titles page; the label names the list it lands in. */
export const MANUAL_TITLE_KINDS: Array<{ value: ManualTitleKind; label: string; list: string }> = [
  { value: 'movie', label: 'Movie', list: 'Movies' },
  { value: 'series', label: 'Show', list: 'Shows' },
  { value: 'documentary', label: 'Documentary', list: 'Documentaries' },
  { value: 'live_performance', label: 'Live performance', list: 'Live Performances' },
  { value: 'home_video', label: 'Home video', list: 'Home Videos' },
];

interface Props {
  /** The kind picked to start with (follows the search's Type and Subtype). */
  defaultKind: ManualTitleKind;
  /** A new record was saved; the page shows it straight away. */
  onAdded: (document: Record<string, unknown>) => void;
}

/** "Not on OMDB or TMDB?": add a title by hand with a type, a name and a year. */
export default function ManualAddTitle({ defaultKind, onAdded }: Props) {
  const [kind, setKind] = useState<ManualTitleKind>(defaultKind);
  const [title, setTitle] = useState('');
  const [year, setYear] = useState('');
  const [saving, setSaving] = useState(false);
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Follow the search's Type / Subtype when that changes.
  useEffect(() => setKind(defaultKind), [defaultKind]);

  const list = MANUAL_TITLE_KINDS.find((k) => k.value === kind)?.list ?? 'your library';

  const save = async () => {
    if (!title.trim() || saving) return;
    setSaving(true);
    setStatus(null);
    setError(null);
    const result = await saveManualTitle(title, year, kind);
    if (result.status === 'error') {
      setError(result.message);
    } else {
      setStatus(result.status === 'created' ? `"${title.trim()}" was added to ${list}.` : result.message);
      if (result.status === 'created' && result.document) onAdded(result.document);
      setTitle('');
      setYear('');
    }
    setSaving(false);
  };

  const onEnter = (event: React.KeyboardEvent) => {
    if (event.key === 'Enter') void save();
  };

  return (
    <Box sx={{ mt: 2.5, pt: 2.5, borderTop: 1, borderColor: 'divider' }}>
      <Typography variant="h6" component="h3">Not on OMDB or TMDB?</Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5, mb: 2 }}>
        Add it by hand: pick what it is, then enter its title and year.
      </Typography>

      {error && <Alert severity="error" sx={{ mb: 1.5 }}>{error}</Alert>}
      {status && <Alert severity="success" sx={{ mb: 1.5 }}>{status}</Alert>}

      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1.5}>
        <FormControl sx={{ minWidth: { xs: '100%', sm: 170 } }}>
          <InputLabel id="manual-title-kind-label">Type</InputLabel>
          <Select
            labelId="manual-title-kind-label"
            label="Type"
            value={kind}
            onChange={(event) => setKind(event.target.value as ManualTitleKind)}
          >
            {MANUAL_TITLE_KINDS.map((k) => <MenuItem key={k.value} value={k.value}>{k.label}</MenuItem>)}
          </Select>
        </FormControl>
        <TextField
          label="Title"
          value={title}
          onChange={(event) => setTitle(event.target.value)}
          onKeyDown={onEnter}
          sx={{ flex: '1 1 260px', maxWidth: { sm: 420 } }}
        />
        <TextField
          label="Year"
          value={year}
          onChange={(event) => setYear(event.target.value.replace(/\D/g, '').slice(0, 4))}
          placeholder="2008"
          slotProps={{ htmlInput: { maxLength: 4, inputMode: 'numeric' } }}
          onKeyDown={onEnter}
          sx={{ width: { sm: 110 } }}
        />
        <Button
          variant="outlined"
          onClick={() => void save()}
          disabled={saving || !title.trim()}
          startIcon={saving ? <CircularProgress size={14} color="inherit" /> : null}
          sx={{ minHeight: 37 }}
        >
          Add to Library
        </Button>
      </Stack>
    </Box>
  );
}
