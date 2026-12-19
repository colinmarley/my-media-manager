'use client';

import React, { useEffect, useRef, useState } from 'react';
import PlayArrowIcon from '@mui/icons-material/PlayArrow';
import {
  Alert, Box, Button, Chip, CircularProgress, ListSubheader, MenuItem, Paper, Stack,
  TextField, TextFieldProps, Tooltip, Typography,
} from '@mui/material';
import useTmdbSeriesEpisodes from '@/hooks/library/useTmdbSeriesEpisodes';
import {
  baseName, episodeOptionLabel, notReadyReason, splitPath, withoutExtension,
} from '@/service/library/heldRipModel';
import { fontFamilies } from '@/theme/tokens';
import { ExtraCategoryInfo, HeldItemUpdate, PendingExtra } from '@/types/library/ExtrasReview.type';
import { formatBytes } from '@/utils/format';
import ContactSheet from './ContactSheet';
import ExtraPlayer, { formatClock } from './ExtraPlayer';

const EPISODE = 'episode';
const SERIES = 'series';
const NONE = '';

const formatDuration = (ms: number | null | undefined): string | null =>
  ms && ms > 0 ? formatClock(Math.round(ms / 1000)) : null;

/**
 * A text field that saves when it loses focus or on Enter, never on each keystroke.
 * It follows `value` when the saved value changes.
 */
export function CommitField({ value, onCommit, ...props }: Omit<TextFieldProps, 'value' | 'onChange'> & {
  value: string;
  onCommit: (value: string) => void;
}) {
  const [draft, setDraft] = useState(value);
  const committed = useRef(value);
  useEffect(() => {
    setDraft(value);
    committed.current = value;
  }, [value]);

  const commit = () => {
    const next = draft.trim();
    if (next === committed.current) {
      if (draft !== next) setDraft(next);
      return;
    }
    committed.current = next;
    onCommit(next);
  };

  return (
    <TextField
      {...props}
      value={draft}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => {
        if (e.key === 'Enter') {
          e.preventDefault();
          commit();
        }
      }}
    />
  );
}

const wholeNumber = (text: string): number | null => {
  if (!/^\d+$/.test(text)) return null;
  return Number(text);
};

/** The library path the title will get, with the file name standing out from its folders. */
function ProposedPath({ path }: { path: string | null | undefined }) {
  if (!path) {
    return <Typography variant="body2" color="text.secondary">Not known yet</Typography>;
  }
  const { folder, file } = splitPath(path);
  return (
    <Typography
      variant="body2"
      component="div"
      sx={{ fontFamily: fontFamilies.mono, fontSize: '0.8rem', overflowWrap: 'anywhere' }}
      aria-label={`Will be filed as ${path}`}
    >
      <Box component="span" sx={{ color: 'text.secondary' }}>{folder}</Box>
      <Box component="strong" sx={{ color: 'text.primary', fontWeight: 600 }}>{file}</Box>
    </Typography>
  );
}

interface Props {
  item: PendingExtra;
  categoryInfo: ExtraCategoryInfo[];
  saving: boolean;
  error: string | null;
  /** Other held titles of the same show set to the same episode. */
  duplicates: PendingExtra[];
  playingFrom: number | null;
  onPlay: (start: number) => void;
  onClosePlayer: () => void;
  onUpdate: (changes: HeldItemUpdate) => void;
  onConfirm: () => void;
}

/**
 * One ripped title held for a confirm: what it is (an episode, or a type of extra), the episode
 * or the name and place of the extra, and where it will be filed. Every choice is saved at once
 * and "Will be filed as" shows the server's answer.
 */
export default function HeldTitleRow({
  item, categoryInfo, saving, error, duplicates, playingFrom, onPlay, onClosePlayer, onUpdate, onConfirm,
}: Props) {
  const isShow = item.mediaType === 'show';
  const isEpisode = isShow && item.kind === 'episode';
  const series = useTmdbSeriesEpisodes(
    isShow ? { tmdbId: item.tmdbId, imdbId: item.imdbId, title: item.title, year: item.year } : null,
    item.season != null ? [item.season] : [],
  );
  const episodes = series.episodesOf(item.season);
  const durationSeconds = item.durationMs && item.durationMs > 0 ? item.durationMs / 1000 : null;
  const notReady = notReadyReason(item);
  const existing = item.existingCopies ?? [];

  // The default name of an extra, taken from where it would be filed while no name is typed.
  const defaultFrom = (it: PendingExtra) => (it.proposedPath ? withoutExtension(baseName(it.proposedPath)) : '');
  const [defaultName, setDefaultName] = useState(() => (item.name ? '' : defaultFrom(item)));
  useEffect(() => {
    if (!saving && !item.name && item.kind !== 'episode' && item.proposedPath) setDefaultName(defaultFrom(item));
  }, [saving, item]);

  const seasonNumbers = [...new Set([
    ...series.seasons.map((s) => s.seasonNumber),
    ...(item.season != null ? [item.season] : []),
  ])].sort((a, b) => a - b);

  const kindValue = isEpisode ? EPISODE : item.category ?? NONE;
  const changeKind = (value: string) => {
    if (value === EPISODE) {
      if (item.kind !== 'episode') onUpdate({ kind: 'episode' });
    } else if (value && (item.kind === 'episode' || value !== item.category)) {
      onUpdate(item.kind === 'episode' ? { kind: 'extra', category: value } : { category: value });
    }
  };

  const titleOf = (episode: number | null | undefined) =>
    episode != null ? episodes?.find((e) => e.episodeNumber === episode)?.title ?? null : null;

  const changeSeason = (season: number) => {
    if (season === item.season) return;
    onUpdate(isEpisode ? { season } : { scope: 'season', season });
  };

  const changeEpisode = (episode: number) => {
    if (episode === item.episode) return;
    const changes: HeldItemUpdate = { episode, episodeTitle: titleOf(episode) };
    if (item.episodeEnd != null && item.episodeEnd <= episode) changes.episodeEnd = null;
    onUpdate(changes);
  };

  const changeEpisodeEnd = (end: number | null) => {
    const next = end != null && item.episode != null && end > item.episode ? end : null;
    if (next === (item.episodeEnd ?? null)) return;
    onUpdate({ episodeEnd: next });
  };

  const belongsTo = item.scope === 'series' || item.season == null ? SERIES : String(item.season);
  const changeBelongsTo = (value: string) => {
    if (value === belongsTo) return;
    if (value === SERIES) onUpdate({ scope: 'series' });
    else changeSeason(Number(value));
  };

  const facts = [
    formatBytes(item.fileSize, { precision: 'video' }),
    formatDuration(item.durationMs),
    item.discTitleIndex != null ? `Disc title ${item.discTitleIndex}` : null,
  ].filter(Boolean) as string[];

  const playing = playingFrom !== null;
  const episodeList = series.status === 'ready' && episodes && episodes.length > 0 ? episodes : null;

  return (
    <Paper variant="outlined" sx={{ p: 1.5 }} aria-busy={saving || undefined}>
      <Stack direction="row" spacing={1} alignItems="flex-start" flexWrap="wrap" useFlexGap>
        <Box sx={{ flex: '1 1 240px', minWidth: 0 }}>
          <Typography variant="body2" fontWeight={500} sx={{ overflowWrap: 'anywhere' }} title={item.filePath}>
            {item.fileName}
          </Typography>
          <Stack direction="row" spacing={0.75} useFlexGap flexWrap="wrap" sx={{ mt: 0.5 }}>
            {facts.map((fact) => <Chip key={fact} label={fact} size="small" variant="outlined" />)}
          </Stack>
        </Box>
        {!playing && (
          <Button size="small" variant="outlined" startIcon={<PlayArrowIcon />} onClick={() => onPlay(0)} sx={{ flexShrink: 0 }}>
            Play
          </Button>
        )}
      </Stack>

      {item.holdReason && (
        <Typography variant="caption" color="text.secondary" component="p" sx={{ mt: 0.75 }}>
          {item.holdReason}
        </Typography>
      )}

      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1.5} useFlexGap flexWrap="wrap" sx={{ mt: 1.5 }} alignItems={{ sm: 'flex-start' }}>
        <TextField
          select
          size="small"
          label="This is"
          value={kindValue}
          onChange={(e) => changeKind(e.target.value)}
          sx={{ minWidth: 200 }}
          slotProps={{ select: { displayEmpty: true }, inputLabel: { shrink: true } }}
        >
          <MenuItem value={NONE} disabled><em>Choose…</em></MenuItem>
          {isShow && <MenuItem value={EPISODE}>Episode</MenuItem>}
          {isShow && <ListSubheader>Extra</ListSubheader>}
          {categoryInfo.map((c) => (
            <MenuItem key={c.category} value={c.category}>{c.label}</MenuItem>
          ))}
        </TextField>

        {isEpisode && (
          <>
            {series.status === 'ready' ? (
              <TextField
                select
                size="small"
                label="Season"
                value={item.season != null ? String(item.season) : NONE}
                onChange={(e) => changeSeason(Number(e.target.value))}
                sx={{ minWidth: 120 }}
                slotProps={{ select: { displayEmpty: true }, inputLabel: { shrink: true } }}
              >
                <MenuItem value={NONE} disabled><em>Choose…</em></MenuItem>
                {seasonNumbers.map((n) => <MenuItem key={n} value={String(n)}>Season {n}</MenuItem>)}
              </TextField>
            ) : (
              <CommitField
                size="small"
                label="Season"
                slotProps={{ htmlInput: { inputMode: 'numeric' } }}
                value={item.season != null ? String(item.season) : ''}
                onCommit={(text) => { const n = wholeNumber(text); if (n != null) changeSeason(n); }}
                sx={{ width: 100 }}
              />
            )}

            {episodeList ? (
              <TextField
                select
                size="small"
                label="Episode"
                value={item.episode != null ? String(item.episode) : NONE}
                onChange={(e) => changeEpisode(Number(e.target.value))}
                sx={{ minWidth: 220, maxWidth: { sm: 320 } }}
                slotProps={{ select: { displayEmpty: true }, inputLabel: { shrink: true } }}
              >
                <MenuItem value={NONE} disabled><em>Choose…</em></MenuItem>
                {item.episode != null && !episodeList.some((e) => e.episodeNumber === item.episode) && (
                  <MenuItem value={String(item.episode)}>{episodeOptionLabel(item.episode, item.episodeTitle)}</MenuItem>
                )}
                {episodeList.map((e) => (
                  <MenuItem key={e.episodeNumber} value={String(e.episodeNumber)}>
                    {episodeOptionLabel(e.episodeNumber, e.title)}
                  </MenuItem>
                ))}
              </TextField>
            ) : (
              <CommitField
                size="small"
                label="Episode"
                slotProps={{ htmlInput: { inputMode: 'numeric' } }}
                value={item.episode != null ? String(item.episode) : ''}
                onCommit={(text) => { const n = wholeNumber(text); if (n != null) changeEpisode(n); }}
                sx={{ width: 100 }}
                helperText={series.status === 'loading' ? 'Loading episode names…' : undefined}
              />
            )}

            {episodeList ? (
              <TextField
                select
                size="small"
                label="Through episode"
                value={item.episodeEnd != null ? String(item.episodeEnd) : NONE}
                onChange={(e) => changeEpisodeEnd(e.target.value ? Number(e.target.value) : null)}
                disabled={item.episode == null}
                helperText="For a double episode"
                sx={{ minWidth: 170, maxWidth: { sm: 280 } }}
                slotProps={{ select: { displayEmpty: true }, inputLabel: { shrink: true } }}
              >
                <MenuItem value={NONE}><em>Just this one</em></MenuItem>
                {episodeList.filter((e) => item.episode != null && e.episodeNumber > item.episode).map((e) => (
                  <MenuItem key={e.episodeNumber} value={String(e.episodeNumber)}>
                    {episodeOptionLabel(e.episodeNumber, e.title)}
                  </MenuItem>
                ))}
              </TextField>
            ) : (
              <CommitField
                size="small"
                label="Through episode"
                slotProps={{ htmlInput: { inputMode: 'numeric' } }}
                value={item.episodeEnd != null ? String(item.episodeEnd) : ''}
                onCommit={(text) => changeEpisodeEnd(text ? wholeNumber(text) : null)}
                disabled={item.episode == null}
                helperText="For a double episode"
                sx={{ width: 150 }}
              />
            )}
          </>
        )}

        {!isEpisode && (
          <>
            <CommitField
              size="small"
              label="Name"
              value={item.name ?? ''}
              placeholder={defaultName || undefined}
              onCommit={(name) => onUpdate({ name })}
              helperText="Shown in Jellyfin as the extra's title"
              sx={{ flex: '1 1 220px', minWidth: 0 }}
              slotProps={{ inputLabel: { shrink: true } }}
            />
            {isShow && (
              <TextField
                select
                size="small"
                label="Belongs to"
                value={belongsTo}
                onChange={(e) => changeBelongsTo(e.target.value)}
                sx={{ minWidth: 160 }}
              >
                <MenuItem value={SERIES}>Whole series</MenuItem>
                {seasonNumbers.map((n) => <MenuItem key={n} value={String(n)}>Season {n}</MenuItem>)}
              </TextField>
            )}
          </>
        )}
      </Stack>

      {duplicates.length > 0 && (
        <Alert severity="warning" sx={{ mt: 1, py: 0 }}>
          Also assigned to {duplicates.map((d) => (
            d.discTitleIndex != null
              ? `disc title ${d.discTitleIndex}${d.ripId && d.ripId !== item.ripId ? ' of another disc' : ''}`
              : d.fileName
          )).join(', ')}
        </Alert>
      )}

      {isEpisode && existing.length > 0 && (
        <Alert severity="warning" sx={{ mt: 1, py: 0 }}>
          This episode is already in the library
          {existing.length === 1 ? ': ' : ` (${existing.length} files): `}
          <Box component="span" sx={{ fontFamily: fontFamilies.mono, fontSize: '0.8rem', overflowWrap: 'anywhere' }}>
            {existing.map(baseName).join(', ')}
          </Box>
          . Confirming keeps {existing.length === 1 ? 'that file' : 'those files'} and adds this one as another copy beside {existing.length === 1 ? 'it' : 'them'}.
        </Alert>
      )}

      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1.5} alignItems={{ sm: 'flex-end' }} sx={{ mt: 1.5 }}>
        <Box sx={{ flex: 1, minWidth: 0 }}>
          <Typography variant="caption" color="text.secondary" component="div">
            Will be filed as
            {saving && (
              <Box component="span" role="status" sx={{ ml: 1, display: 'inline-flex', alignItems: 'center', gap: 0.5 }}>
                <CircularProgress size={10} /> Saving…
              </Box>
            )}
          </Typography>
          <ProposedPath path={item.proposedPath} />
        </Box>
        <Tooltip title={notReady ?? ''}>
          <span>
            <Button variant="contained" size="small" onClick={onConfirm} disabled={Boolean(notReady) || saving} sx={{ flexShrink: 0 }}>
              Confirm and file
            </Button>
          </span>
        </Tooltip>
      </Stack>

      {error && <Alert severity="error" sx={{ mt: 1 }}>{error}</Alert>}

      <Box sx={{ mt: 1.5 }}>
        {playing && (
          <ExtraPlayer
            id={item.id}
            fileName={item.fileName}
            start={playingFrom}
            durationSeconds={durationSeconds}
            onJump={onPlay}
            onClose={onClosePlayer}
          />
        )}
        {item.hasContactSheet && (
          <ContactSheet id={item.id} fileName={item.fileName} durationSeconds={durationSeconds} onPlayFrom={onPlay} />
        )}
      </Box>
    </Paper>
  );
}
