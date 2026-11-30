'use client';

import React, { useEffect } from 'react';
import { Box, Button, CssBaseline, Stack } from '@mui/material';
import { ThemeProvider } from '@mui/material/styles';
import { ErrorOutline } from '@mui/icons-material';
import EmptyState from '@/components/ui/EmptyState';
import { fontVariables } from '@/theme/fonts';
import { borders, surfaces } from '@/theme/tokens';
import theme from './theme';

/**
 * Shown when the app itself failed (the root layout, the sidebar or the top bar), where error.tsx
 * cannot help because it renders inside that layout. It replaces the whole document, so it brings
 * its own <html>, theme and baseline; Home is a full page load, which starts the app afresh.
 */
export default function GlobalError({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  const technical = [error.message || String(error), error.digest ? `Reference: ${error.digest}` : null]
    .filter(Boolean)
    .join('\n');

  return (
    <html lang="en" className={fontVariables}>
      <head>
        <title>Something went wrong · Media Manager</title>
      </head>
      <body>
        <ThemeProvider theme={theme}>
          <CssBaseline />
          <Box component="main" sx={{ maxWidth: 960, mx: 'auto', px: { xs: 2, md: 3 }, py: { xs: 4, md: 8 } }}>
            <EmptyState
              icon={<ErrorOutline />}
              title="Something went wrong"
              description="The app stopped working. Try again; if it keeps happening, reload the page or go back Home."
              action={(
                <Stack direction="row" spacing={1} justifyContent="center">
                  <Button variant="contained" onClick={() => reset()}>Try again</Button>
                  <Button variant="outlined" href="/dashboard">Home</Button>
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
          </Box>
        </ThemeProvider>
      </body>
    </html>
  );
}
