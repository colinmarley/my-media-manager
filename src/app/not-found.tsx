'use client';

import React from 'react';
import Link from 'next/link';
import { Button } from '@mui/material';
import { SearchOff } from '@mui/icons-material';
import EmptyState from '@/components/ui/EmptyState';
import { PageContainer, useDocumentTitle } from '@/components/ui/PageHeader';

/** An address that is not a page of the app. Rendered inside the root layout, so the sidebar stays. */
export default function NotFound() {
  useDocumentTitle('Page not found');
  return (
    <PageContainer>
      <EmptyState
        icon={<SearchOff />}
        title="Page not found"
        description="There is no page at this address. It may have moved; use the sidebar or go back Home."
        action={<Button variant="contained" component={Link} href="/dashboard">Home</Button>}
      />
    </PageContainer>
  );
}
