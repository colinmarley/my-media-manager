'use client';

import React from 'react';
import { Chip, FormControl, MenuItem, Select } from '@mui/material';
import { EXTRAS_CATEGORIES, EXTRAS_CATEGORY_LABELS, ExtrasCategory } from '@/types/disc-ripper/DiscRipper.type';
import type { ExtrasTypeOption } from '@/types/disc-ripper/DiscRipper.type';

/**
 * Compact per-title extras-taxonomy picker for the title selection list in
 * ConfigureStep. Mirrors tape-ingest's ContentTypeSelector.tsx conceptually
 * (categorized selection with a confirming Chip) but as a Select dropdown
 * rather than a ButtonGroup, since it needs to fit inline in a dense per-title
 * row alongside the show episode-assignment control.
 *
 * "Main Feature" (empty string) means this title is NOT an extra — the ripper
 * names it by the normal movie/episode rule.
 *
 * `options` is the ripper's own list (GET /naming/extras-types); without it
 * (an older ripper, or not loaded yet) the library's categories are offered.
 */
export default function ExtrasTypeSelector({
  value,
  onChange,
  options,
}: {
  value: ExtrasCategory | '';
  onChange: (value: ExtrasCategory | '') => void;
  options?: ExtrasTypeOption[] | null;
}) {
  const choices = options?.length
    ? options.map((o) => ({ value: o.value, label: o.label }))
    : EXTRAS_CATEGORIES.map((c) => ({ value: c as string, label: EXTRAS_CATEGORY_LABELS[c] }));
  const labelOf = (v: string) =>
    choices.find((c) => c.value === v)?.label ?? EXTRAS_CATEGORY_LABELS[v as ExtrasCategory] ?? v;

  return (
    <FormControl size="small" sx={{ minWidth: 180 }}>
      <Select
        value={value}
        displayEmpty
        onChange={(e) => onChange(e.target.value as ExtrasCategory | '')}
      >
        <MenuItem value="">
          <em>Main Feature</em>
        </MenuItem>
        {choices.map((choice) => (
          <MenuItem key={choice.value} value={choice.value}>
            {choice.label}
          </MenuItem>
        ))}
      </Select>
      {value !== '' && (
        <Chip
          label={labelOf(value)}
          size="small"
          color="secondary"
          variant="outlined"
          sx={{ mt: 0.5, alignSelf: 'flex-start' }}
        />
      )}
    </FormControl>
  );
}
