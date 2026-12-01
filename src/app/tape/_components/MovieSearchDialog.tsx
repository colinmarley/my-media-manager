'use client';
import React, { useState } from 'react';
import { Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, Stack, Typography } from '@mui/material';
import { MovieMetadata } from '@/types/tape-ingest/TapeIngest.type';
import TitleSearch from '@/components/search/TitleSearch';
import type { SearchResult } from '@/service/library/MediaAssignmentSearchService';

interface Props { open: boolean; fileName: string; onClose: () => void; onAssign: (m: MovieMetadata) => void; }

const toMovieMetadata = (result: SearchResult): MovieMetadata => ({
  imdbId: result.imdbId,
  title: result.title,
  year: parseInt(result.year, 10),
  poster: result.poster,
});

export default function MovieSearchDialog({ open, fileName, onClose, onAssign }: Props) {
  const [selected, setSelected] = useState<SearchResult | null>(null);
  const movie = selected ? toMovieMetadata(selected) : null;

  const confirm = () => { if (movie) { onAssign(movie); setSelected(null); } };

  return (
    <Dialog open={open} onClose={onClose} fullWidth maxWidth="sm">
      <DialogTitle>Assign Movie — {fileName}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <TitleSearch sources={['omdb']} mediaType="movie" label="Search by title" value={selected} onChange={setSelected} />
          {movie && (
            <Box sx={{ p: 1, bgcolor: 'action.hover', borderRadius: 1 }}>
              <Typography variant="caption" color="text.secondary">Goes to:</Typography>
              <Typography variant="body2" sx={{ fontFamily: 'monospace' }}>
                {movie.title} ({movie.year})/{movie.title} ({movie.year}).mp4
              </Typography>
            </Box>
          )}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" onClick={confirm} disabled={!movie}>Assign</Button>
      </DialogActions>
    </Dialog>
  );
}
