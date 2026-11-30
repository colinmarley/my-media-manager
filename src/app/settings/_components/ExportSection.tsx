'use client';

import React from 'react';
import { Button, Paper, Stack, Typography } from '@mui/material';
import DownloadIcon from '@mui/icons-material/Download';
import { EXPORT_LINKS } from '@/service/system/SystemStatusService';

/** CSV downloads of the catalog, for a spreadsheet or a backup of the list. */
export default function ExportSection() {
  return (
    <Paper variant="outlined" sx={{ p: 2.5 }}>
      <Typography variant="h5" component="h2">Export</Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5, mb: 2, maxWidth: '72ch' }}>
        Download your catalog as CSV files that open in any spreadsheet program. Titles lists every movie and
        series; Discs &amp; Tapes lists each physical item with its box or case, the titles on it, where it is
        kept and who has it on loan.
      </Typography>
      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1.5}>
        <Button variant="contained" startIcon={<DownloadIcon />} component="a" href={EXPORT_LINKS.titles} download>
          Titles (CSV)
        </Button>
        <Button variant="contained" startIcon={<DownloadIcon />} component="a" href={EXPORT_LINKS.media} download>
          Discs &amp; Tapes (CSV)
        </Button>
      </Stack>
    </Paper>
  );
}
