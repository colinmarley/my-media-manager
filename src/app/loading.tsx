'use client';

import React from 'react';
import { Box, CircularProgress, Typography } from '@mui/material';
import { PageContainer } from '@/components/ui/PageHeader';

/** Shown while a page's code loads after a click in the sidebar; the shell stays in place. */
export default function Loading() {
  return (
    <PageContainer>
      <Box role="status" aria-live="polite" sx={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 1.5, py: 8 }}>
        <CircularProgress size={20} />
        <Typography variant="body2" color="text.secondary">Loading…</Typography>
      </Box>
    </PageContainer>
  );
}
