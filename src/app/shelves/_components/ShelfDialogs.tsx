'use client';

import React, { useEffect, useMemo, useState } from 'react';
import {
  Alert, Button, Checkbox, Dialog, DialogActions, DialogContent, DialogContentText, DialogTitle,
  FormControl, InputLabel, List, ListItemButton, ListItemIcon, ListItemText, MenuItem, Select, Stack, TextField, Typography,
} from '@mui/material';

import {
  renameLocation, saveLocationMeta, StorageLocation,
} from '@/service/catalog/StorageLocationService';
import { mergeDisc } from '@/service/catalog/DiscCatalogService';
import { mergeTape } from '@/service/catalog/TapeCatalogService';
import { StorageType } from '@/types/catalog/Common.type';
import { CatalogDisc } from '@/types/catalog/Disc.type';
import { CatalogTape } from '@/types/catalog/Tape.type';
import { normalizeStorageId, STORAGE_ID_PATTERN, STORAGE_TYPES } from '@/utils/storageLocation';

const message = (error: unknown, fallback: string) => (error instanceof Error ? error.message : fallback);

const sameId = (a: string, b: string) => a.trim().toUpperCase() === b.trim().toUpperCase();

/**
 * A new box or binder (`location` null), or the name, capacity and notes of an existing one.
 * A new one starts on the next free ID.
 */
export function ShelfDetailsDialog({
  open, location, existing, suggestedId, onClose, onSaved,
}: {
  open: boolean;
  location: StorageLocation | null;
  existing: StorageLocation[];
  suggestedId: string;
  onClose: () => void;
  onSaved: (type: StorageType, id: string) => void;
}) {
  const isNew = !location;
  const [storageType, setStorageType] = useState<StorageType>('Box');
  const [storageId, setStorageId] = useState('');
  const [name, setName] = useState('');
  const [capacity, setCapacity] = useState('');
  const [notes, setNotes] = useState('');
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    setStorageType(location?.storageType ?? 'Box');
    setStorageId(location?.storageId ?? suggestedId);
    setName(location?.name ?? '');
    setCapacity(location?.capacity ? String(location.capacity) : '');
    setNotes(location?.notes ?? '');
    setError('');
  }, [open, location, suggestedId]);

  const save = async () => {
    const id = isNew ? normalizeStorageId(storageId) : location!.storageId;
    if (isNew && !STORAGE_ID_PATTERN.test(id)) { setError('The ID must look like MED0001 (MED followed by 4 digits).'); return; }
    if (isNew && existing.some((other) => sameId(other.storageId, id))) { setError(`${id} is already in use. Pick another ID.`); return; }
    const count = capacity.trim() ? Number(capacity) : undefined;
    if (count !== undefined && (!Number.isInteger(count) || count < 1 || count > 10000)) {
      setError('Capacity is a whole number between 1 and 10000, or empty.');
      return;
    }
    setSaving(true);
    setError('');
    try {
      await saveLocationMeta(storageType, id, {
        ...(name.trim() ? { name: name.trim() } : {}),
        ...(count ? { capacity: count } : {}),
        ...(notes.trim() ? { notes: notes.trim() } : {}),
      });
      onSaved(storageType, id);
      onClose();
    } catch (e) {
      setError(message(e, 'Could not save.'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onClose={saving ? undefined : onClose} maxWidth="xs" fullWidth>
      <DialogTitle>{isNew ? 'New box or binder' : `${location!.storageType} ${location!.storageId}`}</DialogTitle>
      <DialogContent>
        <Stack
          spacing={2}
          sx={{ pt: 1 }}
          component="form"
          onSubmit={(event: React.FormEvent) => { event.preventDefault(); void save(); }}
        >
          {error && <Alert severity="error">{error}</Alert>}
          {isNew && (
            <Stack direction="row" spacing={2}>
              <FormControl size="small" sx={{ minWidth: 120 }}>
                <InputLabel id="shelf-type-label">Kind</InputLabel>
                <Select
                  labelId="shelf-type-label" label="Kind" value={storageType}
                  onChange={(e) => setStorageType(e.target.value as StorageType)}
                >
                  {STORAGE_TYPES.map((type) => <MenuItem key={type} value={type}>{type}</MenuItem>)}
                </Select>
              </FormControl>
              <TextField
                label="ID" value={storageId} onChange={(e) => setStorageId(e.target.value)}
                size="small" fullWidth helperText="Written on the label. The next free one is filled in."
              />
            </Stack>
          )}
          <TextField
            label="Name" value={name} onChange={(e) => setName(e.target.value)} size="small" fullWidth autoFocus
            placeholder="For example: Hall cupboard, top shelf" slotProps={{ htmlInput: { maxLength: 100 } }}
          />
          <TextField
            label="Capacity" value={capacity} onChange={(e) => setCapacity(e.target.value)} size="small"
            helperText="How many discs or tapes fit. Leave empty if you do not count."
            slotProps={{ htmlInput: { inputMode: 'numeric' } }}
          />
          <TextField
            label="Notes" value={notes} onChange={(e) => setNotes(e.target.value)} size="small" fullWidth multiline minRows={2}
            slotProps={{ htmlInput: { maxLength: 1000 } }}
          />
          {/* Lets Enter in a single-line field save. */}
          <button type="submit" hidden aria-hidden tabIndex={-1} />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={saving}>Cancel</Button>
        <Button variant="contained" onClick={save} disabled={saving}>{saving ? 'Saving…' : isNew ? 'Create' : 'Save'}</Button>
      </DialogActions>
    </Dialog>
  );
}

/** Gives a box or binder another ID; everything in it moves along. */
export function ShelfRenameDialog({
  open, location, existing, onClose, onRenamed,
}: {
  open: boolean;
  location: StorageLocation;
  existing: StorageLocation[];
  onClose: () => void;
  onRenamed: (newId: string, moved: number) => void;
}) {
  const [newId, setNewId] = useState('');
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (open) { setNewId(''); setError(''); }
  }, [open]);

  const rename = async () => {
    const id = normalizeStorageId(newId);
    if (!STORAGE_ID_PATTERN.test(id)) { setError('The ID must look like MED0001 (MED followed by 4 digits).'); return; }
    if (existing.some((other) => sameId(other.storageId, id))) { setError(`${id} is already in use. Pick another ID.`); return; }
    setSaving(true);
    setError('');
    try {
      const result = await renameLocation(location.storageType, location.storageId, id);
      onRenamed(result.to, result.moved);
      onClose();
    } catch (e) {
      setError(message(e, 'Could not change the ID.'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onClose={saving ? undefined : onClose} maxWidth="xs" fullWidth>
      <DialogTitle>Change the ID of {location.storageType} {location.storageId}</DialogTitle>
      <DialogContent>
        <DialogContentText sx={{ mb: 2 }}>
          {location.itemCount === 0
            ? 'Nothing is in it yet.'
            : `The ${location.itemCount} ${location.itemCount === 1 ? 'item' : 'items'} in it move to the new ID.`}{' '}
          A label already printed for {location.storageId} will no longer match: print a new one.
        </DialogContentText>
        {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}
        <TextField
          label="New ID" value={newId} onChange={(e) => setNewId(e.target.value)} size="small" fullWidth autoFocus
          placeholder="MED0001"
          onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); void rename(); } }}
        />
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={saving}>Cancel</Button>
        <Button variant="contained" onClick={rename} disabled={saving || !newId.trim()}>{saving ? 'Changing…' : 'Change ID'}</Button>
      </DialogActions>
    </Dialog>
  );
}

type Loose = { kind: 'disc'; item: CatalogDisc } | { kind: 'tape'; item: CatalogTape };

/** Puts discs and tapes that have no location yet into this box or binder. */
export function PutInShelfDialog({
  open, location, discs, tapes, onClose, onDone,
}: {
  open: boolean;
  location: Pick<StorageLocation, 'storageType' | 'storageId'>;
  /** Every disc and tape; the dialog lists the ones without a location. */
  discs: CatalogDisc[];
  tapes: CatalogTape[];
  onClose: () => void;
  onDone: (count: number) => void;
}) {
  const [filter, setFilter] = useState('');
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (open) { setFilter(''); setPicked(new Set()); setError(''); }
  }, [open]);

  const loose = useMemo<Loose[]>(() => [
    ...discs.filter((d) => !d.storageId).map((item) => ({ kind: 'disc' as const, item })),
    ...tapes.filter((t) => !t.storageId).map((item) => ({ kind: 'tape' as const, item })),
  ], [discs, tapes]);
  const needle = filter.trim().toLowerCase();
  const shown = needle ? loose.filter((entry) => (entry.item.title ?? '').toLowerCase().includes(needle)) : loose;
  const key = (entry: Loose) => `${entry.kind}:${entry.item.id}`;

  const toggle = (entry: Loose) => setPicked((current) => {
    const next = new Set(current);
    if (next.has(key(entry))) next.delete(key(entry));
    else next.add(key(entry));
    return next;
  });

  const put = async () => {
    setSaving(true);
    setError('');
    const where = { storageType: location.storageType, storageId: location.storageId };
    let done = 0;
    try {
      for (const entry of loose.filter((e) => picked.has(key(e)))) {
        if (entry.kind === 'disc') await mergeDisc(entry.item.id, where);
        else await mergeTape(entry.item.id, where);
        done += 1;
      }
      onDone(done);
      onClose();
    } catch (e) {
      // What was moved before the failure stays moved: reload so the list shows it.
      if (done) onDone(done);
      setError(message(e, 'Could not move everything.'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onClose={saving ? undefined : onClose} maxWidth="sm" fullWidth>
      <DialogTitle>Put discs and tapes in {location.storageType} {location.storageId}</DialogTitle>
      <DialogContent>
        {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}
        {loose.length === 0 ? (
          <Typography color="text.secondary">Every disc and tape already has a location.</Typography>
        ) : (
          <>
            <TextField
              label="Find by title" value={filter} onChange={(e) => setFilter(e.target.value)} size="small" fullWidth autoFocus
              helperText={`${loose.length} ${loose.length === 1 ? 'disc or tape has' : 'discs and tapes have'} no location yet.`}
            />
            <List dense sx={{ maxHeight: 360, overflow: 'auto', mt: 1 }} aria-label="Discs and tapes without a location">
              {shown.map((entry) => (
                <ListItemButton key={key(entry)} onClick={() => toggle(entry)} disabled={saving} dense>
                  <ListItemIcon sx={{ minWidth: 36 }}>
                    <Checkbox edge="start" size="small" checked={picked.has(key(entry))} tabIndex={-1} disableRipple />
                  </ListItemIcon>
                  <ListItemText
                    primary={entry.item.title}
                    secondary={entry.kind === 'disc' ? (entry.item.format ?? 'Disc') : `Tape${entry.item.tapeType ? ` · ${entry.item.tapeType.toUpperCase()}` : ''}`}
                  />
                </ListItemButton>
              ))}
              {shown.length === 0 && <Typography variant="body2" color="text.secondary" sx={{ p: 1 }}>No title matches.</Typography>}
            </List>
          </>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={saving}>Cancel</Button>
        <Button variant="contained" onClick={put} disabled={saving || picked.size === 0}>
          {saving ? 'Moving…' : picked.size ? `Put ${picked.size} here` : 'Put here'}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
