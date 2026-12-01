'use client';

import React from 'react';
import {
  Box,
  Button,
  Checkbox,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControl,
  FormControlLabel,
  InputLabel,
  MenuItem,
  Select,
  Stack,
  Switch,
  TextField,
  Typography,
} from '@mui/material';
import type { IngressQueueItem } from '@/service/ingress/IngressAutomationService';
import type { SearchResult } from '@/service/library/MediaAssignmentSearchService';
import TitleSearch from '@/components/search/TitleSearch';
import {
  ASSIGN_RESULTS_BATCH_SIZE,
  EpisodeAssignmentMapping,
  withEpisode,
  withEpisodeEnd,
  withSeason,
  withUnknownFlag,
} from '@/service/ingress/ingressQueueModel';

type Props = {
  open: boolean;
  assigning: boolean;
  assignTargetCount: number;
  assignMediaType: 'movie' | 'episode';
  onAssignMediaTypeChange: (value: 'movie' | 'episode') => void;
  selectedAssignResult: SearchResult | null;
  onSelectAssignResult: (value: SearchResult | null) => void;
  assignTargets: IngressQueueItem[];
  episodeMapByItemId: Record<string, EpisodeAssignmentMapping>;
  onEpisodeMappingChange: (itemId: string, mapping: EpisodeAssignmentMapping) => void;
  organizeAfterAssign: boolean;
  onOrganizeAfterAssignChange: (value: boolean) => void;
  onClose: () => void;
  onAssign: () => void;
};

const IngressManualAssignDialog: React.FC<Props> = ({
  open,
  assigning,
  assignTargetCount,
  assignMediaType,
  onAssignMediaTypeChange,
  selectedAssignResult,
  onSelectAssignResult,
  assignTargets,
  episodeMapByItemId,
  onEpisodeMappingChange,
  organizeAfterAssign,
  onOrganizeAfterAssignChange,
  onClose,
  onAssign,
}) => (
  <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth>
    <DialogTitle>Manual Assignment</DialogTitle>
    <DialogContent>
      <Stack spacing={2} sx={{ mt: 1 }}>
        <Typography variant="body2" color="text.secondary">
          Assigning {assignTargetCount} queue item{assignTargetCount === 1 ? '' : 's'}.
        </Typography>

        <FormControl size="small" sx={{ maxWidth: 240 }}>
          <InputLabel id="assign-media-type-label">Assignment Type</InputLabel>
          <Select
            labelId="assign-media-type-label"
            label="Assignment Type"
            value={assignMediaType}
            onChange={(event) => onAssignMediaTypeChange(event.target.value as 'movie' | 'episode')}
          >
            <MenuItem value="movie">Movie</MenuItem>
            <MenuItem value="episode">TV Episode</MenuItem>
          </Select>
        </FormControl>

        <TitleSearch
          sources={['catalog']}
          sourceChoices={['omdb', 'tmdb']}
          allowImdbId
          mediaType={assignMediaType === 'movie' ? 'movie' : 'series'}
          label={assignMediaType === 'movie' ? 'Search movie' : 'Search series'}
          pageSize={ASSIGN_RESULTS_BATCH_SIZE}
          value={selectedAssignResult}
          onChange={onSelectAssignResult}
        />

        {assignMediaType === 'episode' && assignTargets.length > 0 && (
          <Box>
            <Typography variant="subtitle2" sx={{ mb: 1 }}>
              Episode Mapping
            </Typography>
            <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mb: 1 }}>
Mark an entry as Unknown to place it in Season 00 and keep the original filename. For a file
              that holds more than one episode, fill in Through episode with the last one.
            </Typography>
            <Stack spacing={1.2}>
              {assignTargets.map((item) => {
                const mapping = episodeMapByItemId[item.id] || {};
                return (
                  <Box key={item.id} sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }}>
                    <Typography variant="body2" sx={{ minWidth: 260 }} noWrap title={item.file_name}>
                      {item.file_name}
                    </Typography>
                    <FormControlLabel
                      control={
                        <Checkbox
                          size="small"
                          checked={Boolean(mapping.unknown)}
                          onChange={(event) => onEpisodeMappingChange(item.id, withUnknownFlag(mapping, event.target.checked))}
                        />
                      }
                      label="Unknown"
                      sx={{ mr: 1 }}
                    />
                    <TextField
                      label="Season"
                      type="number"
                      size="small"
                      disabled={Boolean(mapping.unknown)}
                      value={mapping.season ?? ''}
                      onChange={(event) => {
                        const seasonValue = event.target.value ? Number(event.target.value) : undefined;
                        onEpisodeMappingChange(item.id, withSeason(mapping, seasonValue));
                      }}
                      sx={{ width: 120 }}
                    />
                    <TextField
                      label="Episode"
                      type="number"
                      size="small"
                      disabled={Boolean(mapping.unknown)}
                      value={mapping.episode ?? ''}
                      onChange={(event) => {
                        const episodeValue = event.target.value ? Number(event.target.value) : undefined;
                        onEpisodeMappingChange(item.id, withEpisode(mapping, episodeValue));
                      }}
                      sx={{ width: 120 }}
                    />
                    <TextField
                      label="Through episode"
                      type="number"
                      size="small"
                      disabled={Boolean(mapping.unknown)}
                      value={mapping.episodeEnd ?? ''}
                      placeholder="—"
                      error={mapping.episodeEnd !== undefined && mapping.episode !== undefined
                        && mapping.episodeEnd < mapping.episode}
                      onChange={(event) => {
                        const endValue = event.target.value ? Number(event.target.value) : undefined;
                        onEpisodeMappingChange(item.id, withEpisodeEnd(mapping, endValue));
                      }}
                      slotProps={{ inputLabel: { shrink: true } }}
                      sx={{ width: 150 }}
                    />
                  </Box>
                );
              })}
            </Stack>
          </Box>
        )}

        <FormControlLabel
          control={
            <Switch
              checked={organizeAfterAssign}
              onChange={(event) => onOrganizeAfterAssignChange(event.target.checked)}
            />
          }
          label="Organize files immediately"
        />
      </Stack>
    </DialogContent>
    <DialogActions>
      <Button onClick={onClose} disabled={assigning}>Cancel</Button>
      <Button variant="contained" onClick={onAssign} disabled={assigning || !selectedAssignResult}>
        {assigning ? 'Assigning…' : 'Assign'}
      </Button>
    </DialogActions>
  </Dialog>
);

export default IngressManualAssignDialog;
