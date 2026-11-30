'use client';

import React from 'react';
import { Box, Typography } from '@mui/material';
import { PageContainer, PageHeader } from '@/components/ui/PageHeader';
import { GLOSSARY } from '@/components/help/glossary';
import { PAGE_PURPOSE } from '@/components/shell/navConfig';
import { borders } from '@/theme/tokens';

/** The app's words, in plain language. Linked from the sidebar footer. */
export default function GlossaryPage() {
  return (
    <PageContainer maxWidth={760}>
      <PageHeader title="Glossary" subtitle={PAGE_PURPOSE.glossary} />
      <Box component="dl" sx={{ m: 0 }}>
        {GLOSSARY.map((entry) => (
          <Box key={entry.id} id={entry.id} sx={{ py: 1.5, borderBottom: `1px solid ${borders.subtle}`, scrollMarginTop: 72 }}>
            <Typography component="dt" variant="subtitle1" sx={{ fontWeight: 600 }}>{entry.term}</Typography>
            <Typography component="dd" variant="body2" color="text.secondary" sx={{ m: 0, mt: 0.25, maxWidth: '72ch' }}>
              {entry.definition}
            </Typography>
          </Box>
        ))}
      </Box>
    </PageContainer>
  );
}
