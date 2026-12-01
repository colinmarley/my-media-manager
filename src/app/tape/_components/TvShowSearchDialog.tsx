'use client';
import React, { useState } from 'react';
import { Button, Dialog, DialogActions, DialogContent, DialogTitle, Stack, TextField, Typography } from '@mui/material';
import { TvShowMetadata } from '@/types/tape-ingest/TapeIngest.type';
import { retrieveEpisodeData } from '@/service/omdb/OmdbService';
import TitleSearch from '@/components/search/TitleSearch';
import type { SearchResult } from '@/service/library/MediaAssignmentSearchService';

interface Props { open: boolean; fileName: string; onClose: () => void; onAssign: (m: TvShowMetadata) => void; }

export default function TvShowSearchDialog({ open, fileName, onClose, onAssign }: Props) {
  const [season, setSeason] = useState('');
  const [episode, setEpisode] = useState('');
  const [selectedSeries, setSelectedSeries] = useState<SearchResult | null>(null);
  const [episodeTitle, setEpisodeTitle] = useState('');
  const [loading, setLoading] = useState(false);

  const pickSeries = (result: SearchResult | null) => {
    setSelectedSeries(result);
    setEpisodeTitle('');
  };

  const loadEpisode = async () => {
    if (!selectedSeries || !season || !episode) return;
    setLoading(true);
    try {
      const data = await retrieveEpisodeData(selectedSeries.imdbId, parseInt(season), parseInt(episode));
      setEpisodeTitle(data.Title || `Episode ${episode}`);
    } catch { setEpisodeTitle(`Episode ${episode}`); }
    finally { setLoading(false); }
  };

  const confirm = () => {
    if (!selectedSeries || !season || !episode) return;
    onAssign({
      seriesImdbId: selectedSeries.imdbId,
      seriesTitle: selectedSeries.title,
      seriesYear: parseInt(selectedSeries.year),
      seasonNumber: parseInt(season),
      episodeNumber: parseInt(episode),
      episodeTitle: episodeTitle || `Episode ${episode}`,
      poster: selectedSeries.poster && selectedSeries.poster !== 'N/A' ? selectedSeries.poster : undefined,
    });
    setSelectedSeries(null); setSeason(''); setEpisode(''); setEpisodeTitle('');
  };

  return (
    <Dialog open={open} onClose={onClose} fullWidth maxWidth="sm">
      <DialogTitle>Assign TV Episode — {fileName}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <TitleSearch sources={['omdb']} mediaType="series" label="Search series" value={selectedSeries} onChange={pickSeries} />
          {selectedSeries && (
            <Stack spacing={1.5}>
              <Stack direction="row" spacing={1}>
                <TextField size="small" label="Season" type="number" value={season} onChange={(e) => setSeason(e.target.value)} sx={{ width: 100 }} slotProps={{ htmlInput: { min: 1 } }} />
                <TextField size="small" label="Episode" type="number" value={episode} onChange={(e) => setEpisode(e.target.value)} sx={{ width: 100 }} slotProps={{ htmlInput: { min: 1 } }} />
                <Button size="small" variant="outlined" onClick={loadEpisode} disabled={!season || !episode || loading}>
                  Load Episode
                </Button>
              </Stack>
              {episodeTitle && <Typography variant="body2">Episode: <strong>{episodeTitle}</strong></Typography>}
            </Stack>
          )}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" onClick={confirm} disabled={!selectedSeries || !season || !episode}>Assign</Button>
      </DialogActions>
    </Dialog>
  );
}
