'use client';

import React, { useEffect, useRef, useState } from 'react';
import {
  Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle,
  FormControl, InputLabel, List, ListItem, ListItemText, MenuItem, Select, Stack, TextField, Typography,
} from '@mui/material';

import { createDisc, searchDiscs } from '@/service/catalog/DiscCatalogService';
import { lookupUpc } from '@/service/catalog/DiscLookupService';
import { DiscFormat, StorageType } from '@/types/catalog/Common.type';
import { CatalogDisc } from '@/types/catalog/Disc.type';
import { formatStorageLocation, storageLocationPayload, validateStorageLocation } from '@/utils/storageLocation';
import StorageLocationFields from './StorageLocationFields';

const FORMATS: DiscFormat[] = ['DVD', 'BLURAY', 'HD_DVD', 'UHD_BLURAY', 'LASERDISC'];
const BARCODE_RE = /^\d{8,14}$/;

const asFormat = (value?: string | null): DiscFormat | undefined => FORMATS.find((f) => f === value);

type Note = { severity: 'info' | 'warning' | 'error' | 'success'; text: string };

/**
 * Adds a pile of discs without the mouse: scan or type a barcode, Enter looks it up, Enter again
 * saves and returns to the barcode field. Format and location carry over from disc to disc. A
 * USB barcode scanner types the digits and presses Enter itself, so the loop is scan, Enter.
 */
export default function QuickAddDiscs({
  open, location, onClose, onAdded,
}: {
  open: boolean;
  /** Start with this box or binder filled in (opened from a shelf). */
  location?: { storageType: StorageType; storageId: string } | null;
  onClose: () => void;
  onAdded: (disc: CatalogDisc) => void;
}) {
  const [barcode, setBarcode] = useState('');
  const [title, setTitle] = useState('');
  const [releaseDate, setReleaseDate] = useState('');
  const [format, setFormat] = useState<DiscFormat | ''>('');
  const [storageType, setStorageType] = useState<StorageType | ''>('');
  const [storageId, setStorageId] = useState('');
  const [storageError, setStorageError] = useState('');
  const [note, setNote] = useState<Note | null>(null);
  const [busy, setBusy] = useState<'lookup' | 'save' | null>(null);
  // The barcode the "you already have this" warning was shown for: Enter again adds a second copy.
  const [duplicateOk, setDuplicateOk] = useState<string | null>(null);
  const [added, setAdded] = useState<CatalogDisc[]>([]);
  const barcodeRef = useRef<HTMLInputElement>(null);
  const titleRef = useRef<HTMLInputElement>(null);
  const seq = useRef(0);

  useEffect(() => {
    if (!open) return;
    seq.current += 1;
    setBarcode('');
    setTitle('');
    setReleaseDate('');
    setFormat('');
    setStorageType(location?.storageType ?? '');
    setStorageId(location?.storageId ?? '');
    setStorageError('');
    setNote(null);
    setBusy(null);
    setDuplicateOk(null);
    setAdded([]);
  }, [open, location?.storageType, location?.storageId]);

  // A field is disabled while a save runs, and a disabled field cannot take focus: remember where
  // the cursor should go and move it once the work is over.
  const focusNext = useRef<React.RefObject<HTMLInputElement | null> | null>(null);
  const focus = (ref: React.RefObject<HTMLInputElement | null>) => { focusNext.current = ref; };
  useEffect(() => {
    if (busy || !focusNext.current) return;
    focusNext.current.current?.focus();
    focusNext.current = null;
  });

  const lookUp = async () => {
    const code = barcode.trim();
    if (!code) { titleRef.current?.focus(); return; }
    if (!BARCODE_RE.test(code)) { setNote({ severity: 'warning', text: 'A barcode is 8 to 14 digits. Fix it, or clear it and type the title.' }); return; }
    const mine = ++seq.current;
    setBusy('lookup');
    setNote(null);
    setDuplicateOk(null);
    try {
      const [owned, result] = await Promise.all([searchDiscs({ barcode: code }), lookupUpc(code).catch(() => null)]);
      if (mine !== seq.current) return;
      const usable = result && result.found && result.looksLikeMedia !== false;
      if (usable) {
        setTitle(result.title || result.rawTitle || '');
        setReleaseDate(result.releaseDate || '');
        const found = asFormat(result.format);
        if (found) setFormat(found);
      }
      if (owned.length > 0) {
        setDuplicateOk(code);
        if (!usable) setTitle(owned[0].title);
        setNote({ severity: 'warning', text: `You already have a disc with this barcode: ${owned[0].title}. Press Enter to add another copy, or scan the next disc.` });
      } else if (usable) {
        setNote({ severity: 'info', text: 'Found. Check the title, then press Enter to save.' });
      } else if (result && result.found) {
        setNote({ severity: 'warning', text: `The barcode matched "${result.rawTitle || result.title}", which does not look like a disc. Type the title, then press Enter.` });
      } else {
        setNote({ severity: 'warning', text: `Nothing found for ${code}. Type the title, then press Enter.` });
      }
      focus(titleRef);
    } finally {
      if (mine === seq.current) setBusy(null);
    }
  };

  const save = async () => {
    const name = title.trim();
    if (!name) { setNote({ severity: 'warning', text: 'Type a title first.' }); return; }
    const code = barcode.trim();
    if (code && !BARCODE_RE.test(code)) { setNote({ severity: 'warning', text: 'A barcode is 8 to 14 digits. Fix it or clear it.' }); return; }
    const locationError = validateStorageLocation(storageType, storageId);
    setStorageError(locationError);
    if (locationError) return;
    const mine = ++seq.current;
    setBusy('save');
    try {
      // A barcode typed after the lookup has not been checked against what you own yet.
      if (code && duplicateOk !== code) {
        const owned = await searchDiscs({ barcode: code });
        if (mine !== seq.current) return;
        if (owned.length > 0) {
          setDuplicateOk(code);
          setNote({ severity: 'warning', text: `You already have a disc with this barcode: ${owned[0].title}. Press Enter again to add another copy.` });
          return;
        }
      }
      const saved = await createDisc({
        title: name,
        barcode: code || undefined,
        format: format || undefined,
        releaseDate: releaseDate || undefined,
        isPartOfSet: false,
        isRentalDisc: false,
        containsSpecialFeatures: false,
        ...storageLocationPayload(storageType, storageId),
      });
      if (mine !== seq.current) return;
      setAdded((current) => [saved, ...current]);
      onAdded(saved);
      setBarcode('');
      setTitle('');
      setReleaseDate('');
      setDuplicateOk(null);
      setNote({ severity: 'success', text: `Saved "${saved.title}". Scan the next disc.` });
      focus(barcodeRef);
    } catch (e) {
      if (mine === seq.current) setNote({ severity: 'error', text: e instanceof Error ? e.message : 'Could not save the disc.' });
    } finally {
      if (mine === seq.current) setBusy(null);
    }
  };

  const onEnter = (action: () => void) => (event: React.KeyboardEvent) => {
    if (event.key !== 'Enter' || busy) return;
    event.preventDefault();
    action();
  };

  return (
    <Dialog
      open={open} onClose={busy === 'save' ? undefined : onClose} maxWidth="sm" fullWidth
      // The whole point is typing straight away: put the cursor in Barcode once the dialog is in place.
      // A scan that arrived while the dialog was still opening has already moved on to Title: leave it there.
      slotProps={{ transition: { onEntered: () => { if (document.activeElement !== titleRef.current) barcodeRef.current?.focus(); } } }}
    >
      <DialogTitle>Add several discs</DialogTitle>
      <DialogContent>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          Scan or type a barcode and press Enter to look it up. Press Enter again to save and start the next disc.
          No barcode? Press Enter on the empty field and type the title.
        </Typography>
        <Stack spacing={2}>
          <TextField
            label="Barcode" value={barcode} inputRef={barcodeRef} autoFocus fullWidth size="small"
            onChange={(e) => { setBarcode(e.target.value); setDuplicateOk(null); }}
            onKeyDown={onEnter(() => void lookUp())}
            disabled={busy === 'save'}
            helperText={busy === 'lookup' ? 'Looking up…' : ' '}
            slotProps={{ htmlInput: { inputMode: 'numeric', autoComplete: 'off' } }}
          />
          <TextField
            label="Title" value={title} inputRef={titleRef} fullWidth size="small"
            onChange={(e) => setTitle(e.target.value)}
            onKeyDown={onEnter(() => void save())}
            disabled={busy === 'save'}
            slotProps={{ htmlInput: { autoComplete: 'off' } }}
          />
          <Box aria-live="polite" sx={{ minHeight: 48 }}>
            {note && <Alert severity={note.severity}>{note.text}</Alert>}
          </Box>
          <Typography variant="overline" color="text.secondary">Kept for every disc you add</Typography>
          <FormControl size="small" sx={{ maxWidth: 220 }}>
            <InputLabel id="quick-format-label">Format</InputLabel>
            <Select labelId="quick-format-label" label="Format" value={format} onChange={(e) => setFormat(e.target.value as DiscFormat)}>
              <MenuItem value=""><em>From the barcode</em></MenuItem>
              {FORMATS.map((f) => <MenuItem key={f} value={f}>{f}</MenuItem>)}
            </Select>
          </FormControl>
          <StorageLocationFields
            storageType={storageType} storageId={storageId} error={storageError}
            onTypeChange={setStorageType} onIdChange={setStorageId}
          />
          {added.length > 0 && (
            <Box>
              <Typography variant="subtitle2">Added now ({added.length})</Typography>
              <List dense aria-label="Discs added now" sx={{ maxHeight: 160, overflow: 'auto' }}>
                {added.map((disc) => (
                  <ListItem key={disc.id} disableGutters>
                    <ListItemText
                      primary={disc.title}
                      secondary={[disc.format, formatStorageLocation(disc)].filter(Boolean).join(' · ') || undefined}
                    />
                  </ListItem>
                ))}
              </List>
            </Box>
          )}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={busy === 'save'}>{added.length ? 'Done' : 'Cancel'}</Button>
        <Button variant="contained" onClick={() => void save()} disabled={!!busy || !title.trim()}>
          {busy === 'save' ? 'Saving…' : 'Save and next'}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
