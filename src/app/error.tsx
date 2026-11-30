'use client';

import React, { useEffect } from 'react';
import Link from 'next/link';
import { Box, Button, Stack } from '@mui/material';
import { ErrorOutline } from '@mui/icons-material';
import EmptyState from '@/components/ui/EmptyState';
import { PageContainer, useDocumentTitle } from '@/components/ui/PageHeader';
import { borders, surfaces } from '@/theme/tokens';

/**
 * Shown in place of a page that failed while rendering. It sits inside the root layout, so the
 * sidebar and top bar stay and the rest of the app keeps working.
 */
export default function AppError({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  useDocumentTitle('Something went wrong');

  useEffect(() => {
    console.error(error);
  }, [error]);

  const technical = [error.message || String(error), error.digest ? `Reference: ${error.digest}` : null]
    .filter(Boolean)
    .join('\n');

  return (
    <PageContainer>
      <EmptyState
        icon={<ErrorOutline />}
        title="Something went wrong on this page"
        description="The page stopped working. Try again; if it keeps happening, go back Home and open the page again."
        action={(
          <Stack direction="row" spacing={1} justifyContent="center">
            <Button variant="contained" onClick={() => reset()}>Try again</Button>
            <Button variant="outlined" component={Link} href="/dashboard">Home</Button>
          </Stack>
        )}
      />
      {technical && (
        <Box component="details" sx={{ maxWidth: 640, mx: 'auto', color: 'text.secondary', fontSize: '0.8125rem' }}>
          <Box component="summary" sx={{ cursor: 'pointer', textAlign: 'center' }}>Technical details</Box>
          <Box
            component="pre"
            sx={{
              mt: 1, p: 1.5, whiteSpace: 'pre-wrap', wordBreak: 'break-word', fontFamily: 'monospace',
              bgcolor: surfaces.sunken, border: `1px solid ${borders.subtle}`, borderRadius: 1,
            }}
          >
            {technical}
          </Box>
        </Box>
      )}
    </PageContainer>
  );
}
