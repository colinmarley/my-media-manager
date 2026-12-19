'use client';

import React, { useEffect, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogContentText,
  DialogTitle,
  MenuItem,
  Stack,
  TextField,
  Typography,
} from '@mui/material';

import { changeExtraType, ExtraChange, fileActionErrorMessage } from '@/service/library/MediaFilesService';
import { extraCategoryOf } from '@/service/library/mediaFileModel';
import { fontFamilies } from '@/theme/tokens';
import { EXTRAS_CATEGORIES, EXTRAS_CATEGORY_FOLDERS, EXTRAS_CATEGORY_LABELS } from '@/types/disc-ripper/DiscRipper.type';
import { ExtraTypeResult, MediaFile } from '@/types/library/MediaFile.type';

interface Props {
  /** The file to edit (an extra) or to make an extra (an episode or unclassified file); null keeps the dialog closed. */
  file: MediaFile | null;
  /** A show: the extra belongs to the whole series or to one season. */
  isSeries: boolean;
  /** The title's seasons, for "Belongs to" (repeats and unknowns are dropped). */
  seasons: (number | null)[];
  onClose: () => void;
  /** After the change is applied: report it and reload the files. */
  onApplied: (result: ExtraTypeResult) => Promise<unknown> | void;
}

type Preview =
  | { kind: 'none' }
  | { kind: 'loading' }
  | { kind: 'ready'; result: ExtraTypeResult }
  | { kind: 'error'; message: string };

const SERIES = 'series';
const NAME_DELAY_MS = 400;

const mono = { fontFamily: fontFamilies.mono, fontSize: '0.8rem', overflowWrap: 'anywhere' } as const;
const fileBase = (path: string) => path.split(/[\\/]/).pop() ?? path;
const withoutExtension = (name: string) => name.replace(/\.[A-Za-z0-9]{1,6}$/, '');
const TYPE_FOLDERS = new Set<string>([...Object.values(EXTRAS_CATEGORY_FOLDERS), 'bloopers']);

/** True for an extra already in a Jellyfin type folder, whose file name is a free title. */
const inTypeFolder = (file: MediaFile) => {
  const parent = (file.relativePath || file.filePath || '').split(/[\\/]/).slice(-2, -1)[0]?.toLowerCase();
  return Boolean(parent && TYPE_FOLDERS.has(parent));
};

function useDebounced<T>(value: T, delay: number): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);
  return debounced;
}

/**
 * An extra's type, name and place. Jellyfin reads the type from the folder the file is in
 * ("deleted scenes", "featurettes") and shows the file name as the extra's title; a show's
 * extra sits with the whole series or in a season folder. Each change is previewed with a dry
 * run; nothing moves until Save.
 */
const EditExtraDialog = ({ file, isSeries, seasons, onClose, onApplied }: Props) => {
  const [category, setCategory] = useState('');
  const [name, setName] = useState('');
  const [nameTouched, setNameTouched] = useState(false);
  const [belongs, setBelongs] = useState(SERIES);
  const [dirty, setDirty] = useState(false);
  const [preview, setPreview] = useState<Preview>({ kind: 'none' });
  const [applying, setApplying] = useState(false);
  const [applyError, setApplyError] = useState<string | null>(null);
  const debouncedName = useDebounced(name, NAME_DELAY_MS);
  // Only a typed name is sent; the default the server fills in must not ask again.
  const sentName = nameTouched ? debouncedName : '';
  const fileId = file?.id ?? null;
  const isExtra = file?.role === 'extra';

  // A fresh dialog for each file, starting from what the file is now.
  useEffect(() => {
    if (!file) return;
    const keepName = file.role === 'extra' && inTypeFolder(file);
    setCategory(extraCategoryOf(file) ?? '');
    setName(keepName ? withoutExtension(file.fileName) : '');
    setNameTouched(keepName);
    setBelongs(file.seasonNumber != null ? String(file.seasonNumber) : SERIES);
    setDirty(false);
    setPreview({ kind: 'none' });
    setApplyError(null);
    // Only a new file starts over; edits to the same file are kept.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fileId]);

  const request = (typedName: string): ExtraChange => {
    const change: ExtraChange = { category };
    if (nameTouched && typedName.trim()) change.name = typedName.trim();
    if (isSeries) {
      if (belongs === SERIES) change.scope = 'series';
      else {
        change.scope = 'season';
        change.season = Number(belongs);
      }
    }
    return change;
  };

  useEffect(() => {
    if (!fileId || !category || !dirty) return;
    let cancelled = false;
    setPreview({ kind: 'loading' });
    setApplyError(null);
    changeExtraType(fileId, request(sentName), true)
      .then((result) => {
        if (cancelled) return;
        setPreview({ kind: 'ready', result });
        // The default name shows in the field until the name is edited.
        if (!nameTouched) setName(result.name || withoutExtension(result.newName));
      })
      .catch((error: unknown) => {
        if (!cancelled) setPreview({ kind: 'error', message: fileActionErrorMessage(error) });
      });
    return () => {
      cancelled = true;
    };
    // `request` reads category, belongs and nameTouched, all listed.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fileId, category, belongs, sentName, nameTouched, dirty, isSeries]);

  const seasonChoices = [...new Set([...seasons, file?.seasonNumber ?? null])]
    .filter((n): n is number => typeof n === 'number' && Number.isFinite(n))
    .sort((a, b) => a - b);

  const apply = async () => {
    if (!file || !category) return;
    setApplying(true);
    setApplyError(null);
    try {
      const result = await changeExtraType(file.id, request(name), false);
      await onApplied(result);
      onClose();
    } catch (error) {
      setApplyError(fileActionErrorMessage(error));
    } finally {
      setApplying(false);
    }
  };

  const nameSettling = nameTouched && name !== debouncedName;
  const ready = preview.kind === 'ready' && !nameSettling;
  const result = preview.kind === 'ready' ? preview.result : null;

  return (
    <Dialog open={file !== null} onClose={applying ? undefined : onClose} maxWidth="sm" fullWidth>
      <DialogTitle>{isExtra ? 'Edit extra' : 'Make this an extra'}</DialogTitle>
      <DialogContent>
        <DialogContentText sx={{ wordBreak: 'break-word', mb: 2 }}>
          <strong>{file?.fileName}</strong> is filed in the folder of its type, which is how Jellyfin knows what
          kind of extra it is, and Jellyfin shows its name as the title. Saving moves the file, with its
          .nfo and subtitles. It stays linked to its disc or tape.
        </DialogContentText>
        <Stack spacing={2}>
          <TextField
            select
            fullWidth
            size="small"
            label="Type"
            value={category}
            onChange={(e) => {
              setCategory(e.target.value);
              setDirty(true);
            }}
            disabled={applying}
          >
            {EXTRAS_CATEGORIES.map((option) => (
              <MenuItem key={option} value={option}>
                {EXTRAS_CATEGORY_LABELS[option]}
              </MenuItem>
            ))}
          </TextField>
          <TextField
            fullWidth
            size="small"
            label="Name"
            value={name}
            onChange={(e) => {
              setName(e.target.value);
              setNameTouched(true);
              setDirty(true);
            }}
            disabled={applying || !category}
            helperText="Shown in Jellyfin as the extra's title. Leave it empty for the default name."
          />
          {isSeries && (
            <TextField
              select
              fullWidth
              size="small"
              label="Belongs to"
              value={belongs}
              onChange={(e) => {
                setBelongs(e.target.value);
                setDirty(true);
              }}
              disabled={applying || !category}
            >
              <MenuItem value={SERIES}>Whole series</MenuItem>
              {seasonChoices.map((n) => (
                <MenuItem key={n} value={String(n)}>Season {n}</MenuItem>
              ))}
            </TextField>
          )}
        </Stack>

        <Box sx={{ mt: 2, minHeight: 72 }} aria-live="polite">
          {!dirty && (
            <Typography variant="body2" color="text.secondary">
              {category ? 'Change the type, name or place to see where it goes.' : 'Choose a type to see where it goes.'}
            </Typography>
          )}
          {dirty && preview.kind === 'loading' && (
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }} role="status">
              <CircularProgress size={18} /> <Typography variant="body2">Working out where it goes…</Typography>
            </Box>
          )}
          {dirty && preview.kind === 'error' && <Alert severity="warning">{preview.message}</Alert>}
          {dirty && result && (
            <>
              <Typography variant="caption" color="text.secondary" component="div">Now</Typography>
              <Typography component="div" sx={{ ...mono, color: 'text.secondary' }} aria-label="Current path">
                {result.currentRelativePath ?? result.currentPath}
              </Typography>
              <Typography variant="caption" color="text.secondary" component="div" sx={{ mt: 1 }}>Moves to</Typography>
              <Typography component="div" sx={mono} aria-label="New path">
                {result.newRelativePath ?? result.newPath}
              </Typography>
              {result.sidecars.length > 0 && (
                <Box sx={{ mt: 1 }}>
                  <Typography variant="caption" color="text.secondary" component="div">Moves with it</Typography>
                  <Box component="ul" sx={{ m: 0, pl: 2.5 }} aria-label="Files that move with it">
                    {result.sidecars.map((sidecar) => (
                      <Typography key={sidecar.to} component="li" sx={mono}>{fileBase(sidecar.to)}</Typography>
                    ))}
                  </Box>
                </Box>
              )}
            </>
          )}
          {applyError && <Alert severity="error" sx={{ mt: 1 }}>{applyError}</Alert>}
        </Box>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={applying}>Cancel</Button>
        <Button onClick={apply} variant="contained" disabled={applying || !ready}>
          {applying ? 'Moving…' : 'Save'}
        </Button>
      </DialogActions>
    </Dialog>
  );
};

export default EditExtraDialog;
