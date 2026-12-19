'use client';

import React, { useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import {
  Alert, Box, Button, Chip, CircularProgress, FormControl, MenuItem,
  Paper, Select, Stack, Typography,
} from '@mui/material';
import EmptyState from '@/components/ui/EmptyState';
import { duplicateEpisodes, groupHeldItems, isHeldRip } from '@/service/library/heldRipModel';
import useExtrasReviewStore from '@/store/useExtrasReviewStore';
import { PendingExtra } from '@/types/library/ExtrasReview.type';
import { formatBytes } from '@/utils/format';
import HeldTitleRow from './HeldTitleRow';

/** An extra already in the library whose type was guessed: pick the type and confirm. */
function OlderExtraRow({ item, saving, error }: { item: PendingExtra; saving: boolean; error: string | null }) {
  const { categoryInfo, setCategory, confirm } = useExtrasReviewStore();
  return (
    <Paper variant="outlined" sx={{ p: 1.5 }}>
      <Stack direction="row" spacing={2} alignItems="center" flexWrap="wrap" useFlexGap>
        <Box sx={{ flex: '1 1 260px', minWidth: 0 }}>
          <Typography variant="body2" fontWeight={500} noWrap title={item.fileName}>
            {item.fileName}
          </Typography>
          <Typography variant="caption" color="text.secondary" sx={{ wordBreak: 'break-all' }}>
            {item.filePath}
          </Typography>
        </Box>

        <Chip label={formatBytes(item.fileSize, { precision: 'video' })} size="small" variant="outlined" sx={{ flexShrink: 0 }} />

        {item.source && (
          <Chip
            label={item.source === 'inferred' ? 'Suggested type' : item.source}
            size="small"
            color={item.source === 'inferred' ? 'info' : 'default'}
            variant="outlined"
            sx={{ flexShrink: 0 }}
          />
        )}

        <FormControl size="small" sx={{ minWidth: 200 }}>
          <Select
            value={item.category ?? ''}
            displayEmpty
            inputProps={{ 'aria-label': 'Type of extra' }}
            onChange={(e) => setCategory(item.id, e.target.value)}
          >
            <MenuItem value="" disabled>
              <em>Choose a type…</em>
            </MenuItem>
            {categoryInfo.map((c) => (
              <MenuItem key={c.category} value={c.category}>{c.label}</MenuItem>
            ))}
          </Select>
        </FormControl>

        <Button
          variant="contained"
          size="small"
          disabled={!item.category || saving}
          startIcon={saving ? <CircularProgress size={14} /> : undefined}
          onClick={() => confirm(item.id)}
        >
          {saving ? 'Saving…' : 'Confirm'}
        </Button>
      </Stack>
      {error && <Alert severity="error" sx={{ mt: 1 }}>{error}</Alert>}
    </Paper>
  );
}

/**
 * Ripped titles held until a person confirms them: is each one the right episode, or the right
 * kind of extra under the right name, and where will it be filed. Confirming files it in the
 * library the way Jellyfin reads it (extras in type folders such as "deleted scenes"). Older
 * rows below are extras already in the library whose type was only guessed.
 * Backend: api/extras.py.
 */
export default function ExtrasReviewPanel() {
  const {
    items, categoryInfo, loading, error, savingIds, rowErrors, confirmingGroups, groupNotices,
    load, update, confirm, confirmGroup, dismissNotice,
  } = useExtrasReviewStore();
  // One player at a time: each is a live transcode on the server.
  const [playing, setPlaying] = useState<{ id: string; start: number } | null>(null);

  useEffect(() => {
    load();
  }, [load]);

  const groups = useMemo(() => groupHeldItems(items), [items]);
  const older = useMemo(() => items.filter((item) => !isHeldRip(item)), [items]);
  const clashes = useMemo(() => duplicateEpisodes(items), [items]);
  // A notice of a group whose titles were all filed has no header left to sit in.
  const orphanNotices = Object.entries(groupNotices).filter(([key]) => !groups.some((g) => g.key === key));

  return (
    <Box sx={{ maxWidth: 960 }}>
      <Stack direction="row" justifyContent="space-between" alignItems="flex-start" spacing={2} sx={{ mb: 2 }}>
        <Typography variant="body2" color="text.secondary">
          Titles from a disc rip wait here until you check them. Make sure each episode has the right
          season and episode, and each extra the right type and name: the name is the title Jellyfin
          shows. Frames from the video help; click one to play from there. Nothing is filed in the
          library until you confirm it.
        </Typography>
        <Button size="small" onClick={() => load()} disabled={loading} sx={{ flexShrink: 0 }}>
          {loading ? <CircularProgress size={16} /> : 'Refresh'}
        </Button>
      </Stack>

      {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}

      {orphanNotices.map(([key, notice]) => (
        <Alert key={key} severity={notice.severity} sx={{ mb: 2 }} onClose={() => dismissNotice(key)}>
          {notice.text}
        </Alert>
      ))}

      {!loading && items.length === 0 && !error && (
        <EmptyState
          compact
          title="Nothing to confirm"
          description="After a disc rip, its episodes and extras wait here so you can check what each one is and the name it gets before it goes into the library."
          action={<Button variant="outlined" component={Link} href="/inbox">Back to all files</Button>}
        />
      )}

      <Stack spacing={3}>
        {groups.map((group) => {
          const ids = group.items.map((i) => i.id);
          const confirming = confirmingGroups.has(group.key);
          const busy = confirming || ids.some((id) => savingIds.has(id));
          const notice = groupNotices[group.key];
          const alreadyThere = group.items.filter(
            (i) => i.kind === 'episode' && (i.existingCopies?.length ?? 0) > 0,
          ).length;
          return (
            <Box component="section" key={group.key} aria-label={group.label}>
              <Stack
                direction={{ xs: 'column', sm: 'row' }}
                spacing={1}
                alignItems={{ sm: 'center' }}
                justifyContent="space-between"
                sx={{ mb: 1 }}
              >
                <Box sx={{ minWidth: 0 }}>
                  <Typography variant="subtitle1" component="h2" fontWeight={600}>{group.label}</Typography>
                  <Typography variant="caption" color="text.secondary">
                    {group.items.length === 1 ? '1 title' : `${group.items.length} titles`} from one disc, in disc order
                  </Typography>
                  {alreadyThere > 0 && (
                    <Typography variant="caption" color="warning.main" component="div">
                      {alreadyThere === 1 ? '1 episode is' : `${alreadyThere} episodes are`} already in the library
                    </Typography>
                  )}
                </Box>
                <Button
                  variant="outlined"
                  size="small"
                  onClick={() => confirmGroup(group.key, ids)}
                  disabled={busy}
                  startIcon={confirming ? <CircularProgress size={14} /> : undefined}
                  sx={{ flexShrink: 0, alignSelf: { xs: 'flex-start', sm: 'center' } }}
                >
                  {confirming ? 'Filing…' : `Confirm all (${ids.length})`}
                </Button>
              </Stack>
              {notice && (
                <Alert severity={notice.severity} sx={{ mb: 1 }} onClose={() => dismissNotice(group.key)}>
                  {notice.text}
                </Alert>
              )}
              <Stack spacing={1.5}>
                {group.items.map((item) => (
                  <HeldTitleRow
                    key={item.id}
                    item={item}
                    categoryInfo={categoryInfo}
                    saving={savingIds.has(item.id)}
                    error={rowErrors[item.id] ?? null}
                    duplicates={clashes.get(item.id) ?? []}
                    playingFrom={playing?.id === item.id ? playing.start : null}
                    onPlay={(start) => setPlaying({ id: item.id, start })}
                    onClosePlayer={() => setPlaying(null)}
                    onUpdate={(changes) => void update(item.id, changes)}
                    onConfirm={() => void confirm(item.id)}
                  />
                ))}
              </Stack>
            </Box>
          );
        })}

        {older.length > 0 && (
          <Box component="section" aria-label="Extras in the library">
            {groups.length > 0 && (
              <Box sx={{ mb: 1 }}>
                <Typography variant="subtitle1" component="h2" fontWeight={600}>Extras in the library</Typography>
                <Typography variant="caption" color="text.secondary">
                  Their type was guessed from the file. Confirm or correct it.
                </Typography>
              </Box>
            )}
            <Stack spacing={1.5}>
              {older.map((item) => (
                <OlderExtraRow key={item.id} item={item} saving={savingIds.has(item.id)} error={rowErrors[item.id] ?? null} />
              ))}
            </Stack>
          </Box>
        )}
      </Stack>
    </Box>
  );
}
