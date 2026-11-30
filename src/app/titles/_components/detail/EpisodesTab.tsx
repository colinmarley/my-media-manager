import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import LiveTvIcon from '@mui/icons-material/LiveTv';
import RefreshIcon from '@mui/icons-material/Refresh';
import {
  Accordion,
  AccordionDetails,
  AccordionSummary,
  Alert,
  Box,
  Button,
  Chip,
  Paper,
  Skeleton,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Typography,
} from '@mui/material';
import React, { useCallback, useEffect, useState } from 'react';

import EmptyState from '@/components/ui/EmptyState';
import { useNotify } from '@/context/NotificationContext';
import {
  EpisodeInfo,
  episodesError,
  EpisodeState,
  getSeriesEpisodes,
  SeasonInfo,
  SeriesEpisodes,
  syncSeriesEpisodes,
} from '@/service/library/EpisodesService';

interface Props {
  /** The series' id (or IMDb id). */
  seriesId: string;
  /** Opens the Edit dialog, where an IMDb or TMDB ID is added. */
  onEdit?: () => void;
}

const STATE_LABEL: Record<EpisodeState, string> = { have: 'Have', missing: 'Missing', upcoming: 'Not aired yet' };
const STATE_COLOR: Record<EpisodeState, 'success' | 'warning' | 'default'> = { have: 'success', missing: 'warning', upcoming: 'default' };

export const seasonLabel = (season: Pick<SeasonInfo, 'seasonNumber' | 'name'>) =>
  season.seasonNumber === 0 ? 'Specials' : `Season ${season.seasonNumber}`;

const stateLabel = (episode: EpisodeInfo) =>
  episode.state === 'upcoming' && !episode.airDate ? 'No air date yet' : STATE_LABEL[episode.state];

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

/** "Have 3 of 5": out of the episodes that have aired (or that you have anyway). */
export const haveText = (have: number, missing: number) => `Have ${have} of ${have + missing}`;

const SeasonGroup = ({ season }: { season: SeasonInfo }) => {
  const label = seasonLabel(season);
  return (
    <Accordion disableGutters slotProps={{ transition: { unmountOnExit: true } }} variant="outlined">
      <AccordionSummary expandIcon={<ExpandMoreIcon />} aria-controls={`season-${season.seasonNumber}-content`} id={`season-${season.seasonNumber}-header`}>
        <Stack direction="row" spacing={1.5} alignItems="center" sx={{ flexWrap: 'wrap' }} useFlexGap>
          <Typography variant="subtitle1" component="h3">{label}</Typography>
          <Chip
            size="small"
            color={season.missingCount > 0 ? 'warning' : season.haveCount > 0 ? 'success' : 'default'}
            label={haveText(season.haveCount, season.missingCount)}
          />
          {season.upcomingCount > 0 && (
            <Typography variant="body2" color="text.secondary">{season.upcomingCount} not aired yet</Typography>
          )}
        </Stack>
      </AccordionSummary>
      <AccordionDetails sx={{ p: 0 }}>
        {season.episodes.length === 0 ? (
          <Typography variant="body2" color="text.secondary" sx={{ p: 2 }}>TMDB lists no episodes for this season.</Typography>
        ) : (
          <Table size="small" aria-label={`${label} episodes`}>
            <TableHead>
              <TableRow>
                <TableCell sx={{ width: 64 }}>#</TableCell>
                <TableCell>Title</TableCell>
                <TableCell sx={{ width: 120 }}>Aired</TableCell>
                <TableCell sx={{ width: 150 }}>Status</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {season.episodes.map((episode) => (
                <TableRow key={episode.id} data-state={episode.state}>
                  <TableCell>{episode.episodeNumber}</TableCell>
                  <TableCell>{episode.title || `Episode ${episode.episodeNumber}`}</TableCell>
                  <TableCell>{episode.airDate || '—'}</TableCell>
                  <TableCell>
                    <Chip
                      size="small"
                      variant={episode.state === 'upcoming' ? 'outlined' : 'filled'}
                      color={STATE_COLOR[episode.state]}
                      label={episode.fileCount > 1 ? `${stateLabel(episode)} (${episode.fileCount} files)` : stateLabel(episode)}
                    />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </AccordionDetails>
    </Accordion>
  );
};

/**
 * The seasons and episodes of a series as TMDB lists them, each marked have / missing / not aired
 * yet from the library's files, with a button that fetches them from TMDB again.
 */
const EpisodesTab = ({ seriesId, onEdit }: Props) => {
  const notify = useNotify();
  const [data, setData] = useState<SeriesEpisodes | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [syncing, setSyncing] = useState(false);

  const load = useCallback(async () => {
    try {
      setData(await getSeriesEpisodes(seriesId));
      setError(null);
    } catch (err) {
      setError(episodesError(err, 'The episodes could not be loaded.'));
    }
  }, [seriesId]);

  useEffect(() => {
    setData(null);
    void load();
  }, [load]);

  const refresh = async () => {
    setSyncing(true);
    try {
      const result = await syncSeriesEpisodes(seriesId);
      if (result.status === 'skipped') {
        notify(result.message, 'info');
      } else if (result.failedSeasons.length > 0) {
        const which = result.failedSeasons.map((s) => (s.seasonNumber === 0 ? 'Specials' : `season ${s.seasonNumber}`)).join(', ');
        notify(`Fetched from TMDB, but ${which} could not be fetched. Try again later.`, 'info');
      } else {
        notify(`Fetched ${plural(result.episodes, 'episode')} from TMDB. ${result.added} new, ${result.updated} changed.`, 'success');
      }
      await load();
    } catch (err) {
      notify(episodesError(err, 'The episodes could not be fetched.'), 'error');
    } finally {
      setSyncing(false);
    }
  };

  if (error && !data) {
    return (
      <Alert severity="error" action={<Button color="inherit" size="small" onClick={() => void load()}>Retry</Button>}>
        {error}
      </Alert>
    );
  }
  if (!data) return <Skeleton variant="rounded" height={160} aria-label="Loading episodes" />;

  const fetchButton = (label: string) => (
    <Button
      variant={data.seasons.length > 0 ? 'outlined' : 'contained'}
      size="small"
      startIcon={<RefreshIcon />}
      onClick={() => void refresh()}
      disabled={syncing || !data.tmdbConfigured}
    >
      {syncing ? 'Fetching…' : label}
    </Button>
  );

  if (!data.hasIds) {
    return (
      <Paper variant="outlined">
        <EmptyState
          icon={<LiveTvIcon />}
          title="No TMDB or IMDb ID"
          description="Episodes are looked up by the show's TMDB or IMDb ID. Add one with Edit, then fetch the episodes."
          action={onEdit ? <Button variant="outlined" onClick={onEdit}>Edit</Button> : undefined}
        />
      </Paper>
    );
  }

  const noKey = !data.tmdbConfigured && (
    <Alert severity="info" sx={{ mb: 2 }}>No TMDB key is set on the server, so episodes cannot be fetched.</Alert>
  );

  if (data.seasons.length === 0) {
    return (
      <Paper variant="outlined">
        {noKey}
        <EmptyState
          icon={<LiveTvIcon />}
          title={data.syncedAt ? 'TMDB lists no episodes for this show' : 'Episodes not fetched yet'}
          description={
            data.syncedAt
              ? 'If the show is on TMDB under another entry, fix its ID with Edit and fetch again.'
              : "Fetch this show's seasons and episodes from TMDB to see which ones you have."
          }
          action={fetchButton(data.syncedAt ? 'Fetch again' : 'Fetch from TMDB')}
        />
      </Paper>
    );
  }

  const { totals } = data;
  return (
    <Box>
      {noKey}
      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1.5} alignItems={{ sm: 'center' }} justifyContent="space-between" sx={{ mb: 2 }}>
        <Box>
          <Typography variant="body1">
            {haveText(totals.have, totals.missing)} episodes
            {totals.missing > 0 ? ` · ${totals.missing} missing` : ''}
            {totals.upcoming > 0 ? ` · ${totals.upcoming} not aired yet` : ''}
          </Typography>
          {data.syncedAt && (
            <Typography variant="body2" color="text.secondary">
              From TMDB, fetched {new Date(data.syncedAt).toLocaleDateString()}
            </Typography>
          )}
        </Box>
        {fetchButton('Refresh from TMDB')}
      </Stack>
      <Stack spacing={1}>
        {data.seasons.map((season) => <SeasonGroup key={season.id} season={season} />)}
      </Stack>
    </Box>
  );
};

export default EpisodesTab;
