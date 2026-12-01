'use client';
import React, { useEffect, useState } from 'react';
import { Box, Button, FormControl, FormLabel, LinearProgress, MenuItem, Select, Stack, ToggleButton, ToggleButtonGroup, Typography } from '@mui/material';
import { Search as ScanIcon } from '@mui/icons-material';
import { FolderPathField } from '@/components/files/FolderPicker';
import { useTapeIngestStore } from '@/store/useTapeIngestStore';
import TapeIngestService from '@/service/tape-ingest/TapeIngestService';
import { TapeType } from '@/types/tape-ingest/TapeIngest.type';

export default function TapeIngestScanner() {
  const { sourcePath, tapeType, scanStatus, scanError, items, setSourcePath, setTapeType, scan, destinationBase, setDestinationBase } = useTapeIngestStore();
  const [scanRoots, setScanRoots] = useState<string[]>([]);
  useEffect(() => {
    TapeIngestService.listScanRoots().then(setScanRoots).catch(() => {});
    TapeIngestService.getSettings().then((s) => {
      if (s.ingress_folder && !sourcePath) setSourcePath(s.ingress_folder);
      // The library folder comes from Settings > Tape (the server's default when unset there).
      if (s.destination_base && !destinationBase) setDestinationBase(s.destination_base);
    }).catch(() => {});
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const totalMinutes = Math.round(items.reduce((acc, i) => acc + (i.durationSeconds ?? 0), 0) / 60);

  return (
    <Box>
      <Typography variant="h6" gutterBottom>Choose a folder and find the tape files</Typography>
      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2} alignItems="flex-end">
        <FormControl sx={{ minWidth: 220, flex: 1 }}>
          <FormLabel sx={{ mb: 0.5, fontSize: 13 }}>Source Path</FormLabel>
          <Stack direction="row" spacing={1} alignItems="flex-start">
            {scanRoots.length > 0 && (
              <Select size="small" value={scanRoots.includes(sourcePath) ? sourcePath : ''} onChange={(e) => setSourcePath(e.target.value)} displayEmpty sx={{ minWidth: 120 }}>
                <MenuItem value="" disabled>Quick pick</MenuItem>
                {scanRoots.map((r) => <MenuItem key={r} value={r}>{r}</MenuItem>)}
              </Select>
            )}
            <FolderPathField label="Folder" placeholder="/media/ingest" value={sourcePath} onChange={setSourcePath}
              browseFrom={scanRoots[0] || '/'} pickerTitle="Choose the folder with the tape files" />
          </Stack>
        </FormControl>

        <FormControl>
          <FormLabel sx={{ mb: 0.5, fontSize: 13 }}>Tape Type</FormLabel>
          <ToggleButtonGroup size="small" exclusive value={tapeType}
            onChange={(_, val: TapeType | null) => val && setTapeType(val)}>
            <ToggleButton value="vhs">VHS</ToggleButton>
            <ToggleButton value="vhs_c">VHS-C</ToggleButton>
            <ToggleButton value="mini_dv">Mini DV</ToggleButton>
          </ToggleButtonGroup>
        </FormControl>

        <Button variant="contained" startIcon={<ScanIcon />} onClick={scan} disabled={!sourcePath || scanStatus === 'scanning'}>
          {scanStatus === 'scanning' ? 'Looking…' : 'Find tape files'}
        </Button>
      </Stack>

      {scanStatus === 'scanning' && <LinearProgress sx={{ mt: 2 }} />}
      {scanStatus === 'error' && <Typography color="error" sx={{ mt: 1 }}>{scanError}</Typography>}
      {scanStatus === 'done' && (
        <Typography sx={{ mt: 1.5 }} color="text.secondary">
          Found {items.length} file{items.length !== 1 ? 's' : ''}{totalMinutes > 0 ? ` · ~${totalMinutes} min total` : ''}
        </Typography>
      )}


    </Box>
  );
}
