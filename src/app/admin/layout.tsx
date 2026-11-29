'use client';

import React, { ReactNode, Suspense, useEffect } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { Box, Tab, Tabs } from '@mui/material';
import useAdminStore from '@/store/useAdminStore';
import { PageContainer, PageHeader } from '@/components/ui/PageHeader';
import { PAGE_PURPOSE } from '@/components/shell/navConfig';

interface AdminLayoutProps {
  children: ReactNode;
}

/** Record-type tabs on /admin (Catalog Records). `value` is the `?view=` key. */
const RECORD_TABS = [
  { label: 'Movies', value: 'Movie' },
  { label: 'Releases', value: 'Release' },
  { label: 'Shows', value: 'Series' },
  { label: 'Seasons', value: 'Season' },
  { label: 'Episodes', value: 'Episode' },
  { label: 'Discs', value: 'Disc' },
  { label: 'Collections', value: 'Collection' },
] as const;

const RECORD_VIEWS = new Set<string>(RECORD_TABS.map((t) => t.value));
const DEFAULT_VIEW = 'Movie';

const isRecordView = (view: string | null | undefined): view is string => Boolean(view) && RECORD_VIEWS.has(view as string);

/** Keeps the admin store in step with `?view=`; anything else falls back to the first form. */
function AdminViewSync() {
  const view = useSearchParams()?.get('view') ?? null;
  const { selectedType, setSelectedType } = useAdminStore();

  useEffect(() => {
    if (isRecordView(view)) {
      if (view !== selectedType) setSelectedType(view);
    } else if (!RECORD_VIEWS.has(selectedType)) {
      setSelectedType(DEFAULT_VIEW);
    }
  }, [view, selectedType, setSelectedType]);

  return null;
}

function CatalogHeader() {
  const router = useRouter();
  const view = useSearchParams()?.get('view') ?? null;
  const { selectedType, setSelectedType } = useAdminStore();
  const current = isRecordView(view) ? view : selectedType;

  return (
    <PageHeader title="Catalog Records" subtitle={PAGE_PURPOSE.catalog}>
      <Tabs
        value={RECORD_VIEWS.has(current) ? current : DEFAULT_VIEW}
        onChange={(_event: React.SyntheticEvent, next: string) => {
          setSelectedType(next);
          router.replace(`/admin?view=${next}`, { scroll: false });
        }}
        variant="scrollable"
        scrollButtons="auto"
        allowScrollButtonsMobile
        aria-label="Record type"
      >
        {RECORD_TABS.map((tab) => <Tab key={tab.value} label={tab.label} value={tab.value} />)}
      </Tabs>
    </PageHeader>
  );
}

/** /admin: the Catalog Records forms under one header with a tab per record type. */
const AdminLayout: React.FC<AdminLayoutProps> = ({ children }) => (
  <PageContainer>
    <Suspense fallback={null}>
      <AdminViewSync />
      <CatalogHeader />
    </Suspense>
    <Box>{children}</Box>
  </PageContainer>
);

export default AdminLayout;
