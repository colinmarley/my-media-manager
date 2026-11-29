'use client';

import React, { useEffect, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Checkbox,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  MenuItem,
  Stack,
  TextField,
  Typography,
} from '@mui/material';

import {
  getTitleEdit,
  lookupMetadata,
  MetadataLookupResult,
  saveTitleEdit,
  TitleEditField,
  TitleEditInfo,
  TitleEditResult,
  titleEditError,
} from '@/service/library/TitleEditService';
import { MEDIA_TYPE_LABELS } from './TitleHeader';

interface Props {
  open: boolean;
  /** The route's type and id: how the title page addresses this title. */
  mediaType: string;
  mediaId: string;
  onClose: () => void;
  onSaved: (result: TitleEditResult) => void;
}

interface Form {
  title: string;
  year: string;
  type: string;
  imdbId: string;
  tmdbId: string;
}

type FieldErrors = Partial<Record<TitleEditField, string>>;

const toForm = (info: TitleEditInfo): Form => ({
  title: info.values.title,
  year: info.values.year == null ? '' : String(info.values.year),
  type: info.values.type,
  imdbId: info.values.imdbId ?? '',
  tmdbId: info.values.tmdbId ?? '',
});

const FIELDS: TitleEditField[] = ['title', 'year', 'type', 'imdbId', 'tmdbId'];

/**
 * Edits what identifies a title: its name, year, type and IMDb / TMDB IDs. "Look up" fills the
 * form from IMDb and TMDB; nothing is saved until Save. Files are not renamed here.
 */
const EditTitleDialog = ({ open, mediaType, mediaId, onClose, onSaved }: Props) => {
  const [info, setInfo] = useState<TitleEditInfo | null>(null);
  const [form, setForm] = useState<Form | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [errors, setErrors] = useState<FieldErrors>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [refresh, setRefresh] = useState(false);
  const [saving, setSaving] = useState(false);
  const [lookingUp, setLookingUp] = useState(false);
  const [lookup, setLookup] = useState<{ severity: 'success' | 'info' | 'warning'; text: string } | null>(null);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setInfo(null);
    setForm(null);
    setLoadError(null);
    setErrors({});
    setFormError(null);
    setLookup(null);
    setRefresh(false);
    getTitleEdit(mediaType, mediaId)
      .then((next) => {
        if (cancelled) return;
        setInfo(next);
        setForm(toForm(next));
      })
      .catch((error: unknown) => {
        if (!cancelled) setLoadError(titleEditError(error).message);
      });
    return () => {
      cancelled = true;
    };
  }, [open, mediaType, mediaId]);

  const busy = saving || lookingUp;
  const start = info ? toForm(info) : null;
  const changedFields = form && start ? FIELDS.filter((key) => form[key].trim() !== start[key]) : [];
  const idsChanged = changedFields.includes('imdbId') || changedFields.includes('tmdbId');
  const hasId = Boolean(form && (form.imdbId.trim() || form.tmdbId.trim()));
  const canLookUp = Boolean(info?.lookupAvailable && form && (hasId || form.title.trim()));
  const nameChanged = changedFields.some((key) => key === 'title' || key === 'year' || key === 'imdbId');

  const set = (key: keyof Form) => (event: React.ChangeEvent<HTMLInputElement>) => {
    const value = event.target.value;
    setForm((current) => (current ? { ...current, [key]: value } : current));
    setErrors((current) => ({ ...current, [key]: undefined }));
    // New IDs mean the stored plot and cast belong to another title.
    if (key === 'imdbId' || key === 'tmdbId') setRefresh(true);
  };

  const fill = (result: MetadataLookupResult) => {
    setForm((current) =>
      current
        ? {
            ...current,
            title: result.title ?? current.title,
            year: result.year == null ? current.year : String(result.year),
            imdbId: result.imdbId ?? current.imdbId,
            tmdbId: result.tmdbId ?? current.tmdbId,
          }
        : current,
    );
    setRefresh(true);
  };

  const lookUp = async () => {
    if (!form || !info) return;
    setLookingUp(true);
    setLookup(null);
    setErrors({});
    try {
      const result = await lookupMetadata({
        catalogType: info.catalogType,
        ...(form.imdbId.trim() ? { imdbId: form.imdbId.trim() } : {}),
        ...(form.tmdbId.trim() ? { tmdbId: form.tmdbId.trim() } : {}),
        // With an ID the ID decides; the title is only searched when there is none.
        ...(hasId ? {} : { title: form.title.trim(), ...(form.year.trim() ? { year: form.year.trim() } : {}) }),
      });
      if (!result.found) {
        setLookup({ severity: 'warning', text: hasId ? 'Nothing was found for these IDs.' : 'Nothing was found for this title and year.' });
        return;
      }
      fill(result);
      const name = [result.title, result.year ? `(${result.year})` : null].filter(Boolean).join(' ');
      setLookup({ severity: 'success', text: `Filled in from ${result.sources.join(' and ')}: ${name}. Check it, then save.` });
    } catch (error) {
      const { field, message } = titleEditError(error);
      if (field) setErrors({ [field]: message });
      else setLookup({ severity: 'warning', text: message });
    } finally {
      setLookingUp(false);
    }
  };

  const save = async () => {
    if (!form || !info) return;
    if (!form.title.trim()) {
      setErrors({ title: 'A title needs a name.' });
      return;
    }
    setSaving(true);
    setFormError(null);
    try {
      const body = Object.fromEntries(changedFields.map((key) => [key, form[key].trim()]));
      const result = await saveTitleEdit(mediaType, mediaId, { ...body, ...(refresh ? { refresh: true } : {}) });
      onSaved(result);
      onClose();
    } catch (error) {
      const { field, message } = titleEditError(error);
      if (field) setErrors({ [field]: message });
      else setFormError(message);
    } finally {
      setSaving(false);
    }
  };

  const nothingToSave = changedFields.length === 0 && !refresh;

  return (
    <Dialog open={open} onClose={busy ? undefined : onClose} maxWidth="sm" fullWidth aria-labelledby="edit-title-heading">
      <DialogTitle id="edit-title-heading">Edit title</DialogTitle>
      <DialogContent>
        {loadError && <Alert severity="error">{loadError}</Alert>}
        {!loadError && !form && (
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, py: 2 }} role="status">
            <CircularProgress size={18} /> <Typography variant="body2">Loading…</Typography>
          </Box>
        )}
        {form && info && (
          <Stack spacing={2} sx={{ pt: 1 }}>
            <TextField
              label="Title"
              value={form.title}
              onChange={set('title')}
              error={Boolean(errors.title)}
              helperText={errors.title}
              disabled={busy}
              fullWidth
              required
              size="small"
            />
            <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
              <TextField
                label="Year"
                value={form.year}
                onChange={set('year')}
                error={Boolean(errors.year)}
                helperText={errors.year ?? (info.catalogType === 'series' ? 'The year the show started' : undefined)}
                disabled={busy}
                size="small"
                sx={{ flex: 1 }}
                slotProps={{ htmlInput: { inputMode: 'numeric', maxLength: 4 } }}
              />
              {info.types.length > 1 && (
                <TextField
                  select
                  label="Type"
                  value={form.type}
                  onChange={set('type')}
                  error={Boolean(errors.type)}
                  helperText={errors.type}
                  disabled={busy}
                  size="small"
                  sx={{ flex: 1 }}
                >
                  {info.types.map((option) => (
                    <MenuItem key={option} value={option}>{MEDIA_TYPE_LABELS[option] ?? option}</MenuItem>
                  ))}
                </TextField>
              )}
            </Stack>
            <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
              <TextField
                label="IMDb ID"
                value={form.imdbId}
                onChange={set('imdbId')}
                error={Boolean(errors.imdbId)}
                helperText={errors.imdbId ?? 'For example tt0111161, or paste the IMDb address'}
                disabled={busy}
                size="small"
                sx={{ flex: 1 }}
              />
              <TextField
                label="TMDB ID"
                value={form.tmdbId}
                onChange={set('tmdbId')}
                error={Boolean(errors.tmdbId)}
                helperText={errors.tmdbId ?? 'A number, for example 278'}
                disabled={busy}
                size="small"
                sx={{ flex: 1 }}
                slotProps={{ htmlInput: { inputMode: 'numeric' } }}
              />
            </Stack>

            <Box>
              <Button
                variant="outlined"
                size="small"
                onClick={lookUp}
                disabled={busy || !canLookUp}
                startIcon={lookingUp ? <CircularProgress size={14} color="inherit" /> : undefined}
              >
                {lookingUp ? 'Looking up…' : 'Look up on IMDb and TMDB'}
              </Button>
              <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 0.5 }}>
                {info.lookupAvailable
                  ? hasId
                    ? 'Fills in the title, the year and the other ID from the IDs above.'
                    : 'Searches by the title and year above and fills in the IDs.'
                  : 'The server has no IMDb or TMDB key, so titles cannot be looked up.'}
              </Typography>
            </Box>
            <Box aria-live="polite">{lookup && <Alert severity={lookup.severity}>{lookup.text}</Alert>}</Box>

            {info.lookupAvailable && (
              <FormControlLabel
                control={<Checkbox checked={refresh} onChange={(event) => setRefresh(event.target.checked)} disabled={busy} />}
                label="Also update the plot, cast and ratings from IMDb and TMDB"
              />
            )}
            {idsChanged && !refresh && (
              <Alert severity="info">The stored plot, cast and ratings belong to the old ID and are removed when you save.</Alert>
            )}
            {changedFields.includes('type') && (
              <Alert severity="info">Changing the type does not move the files: they stay in the folder they are in.</Alert>
            )}
            {nameChanged && (
              <Alert severity="info">
                Folders and files keep their current names. If they no longer match, To-Do lists them under Needs renaming.
              </Alert>
            )}
            {formError && <Alert severity="error">{formError}</Alert>}
          </Stack>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={busy}>Cancel</Button>
        <Button onClick={save} variant="contained" disabled={busy || !form || nothingToSave}>
          {saving ? 'Saving…' : 'Save'}
        </Button>
      </DialogActions>
    </Dialog>
  );
};

export default EditTitleDialog;
