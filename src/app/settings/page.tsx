'use client';

import React, { Suspense } from 'react';
import Link from 'next/link';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { Box, Link as MuiLink, Tab, Tabs, Typography } from '@mui/material';
import { PageContainer, PageHeader } from '@/components/ui/PageHeader';
import { PAGE_PURPOSE } from '@/components/shell/navConfig';
import IngestSettingsTab from './_components/IngestSettingsTab';
import IngestWatcherSection from './_components/IngestWatcherSection';
import TapeSettingsTab from './_components/TapeSettingsTab';
import SecurityTab from './_components/SecurityTab';

/** The watcher's on/off switch, then the settings it runs with. */
function IngestPanel() {
  return (
    <>
      <IngestWatcherSection />
      <IngestSettingsTab />
    </>
  );
}

const SETTINGS_TABS = [
  { value: 'ingest', label: 'Ingest', Panel: IngestPanel },
  { value: 'tape', label: 'Tape', Panel: TapeSettingsTab },
  { value: 'security', label: 'Security', Panel: SecurityTab },
] as const;

type SettingsTab = (typeof SETTINGS_TABS)[number]['value'];

function resolveTab(value: string | null | undefined): SettingsTab {
  return SETTINGS_TABS.some((t) => t.value === value) ? (value as SettingsTab) : 'ingest';
}

function SettingsTabs() {
  const router = useRouter();
  const pathname = usePathname();
  const tab = resolveTab(useSearchParams()?.get('tab'));
  const active = SETTINGS_TABS.find((t) => t.value === tab) ?? SETTINGS_TABS[0];

  return (
    <>
      <Tabs
        value={tab}
        onChange={(_event, next: SettingsTab) => router.replace(`${pathname}?tab=${next}`, { scroll: false })}
        aria-label="Settings sections"
        sx={{ mb: 3 }}
      >
        {SETTINGS_TABS.map((t) => (
          <Tab key={t.value} value={t.value} label={t.label} id={`settings-tab-${t.value}`} aria-controls={`settings-panel-${t.value}`} />
        ))}
      </Tabs>
      <Box role="tabpanel" id={`settings-panel-${tab}`} aria-labelledby={`settings-tab-${tab}`}>
        <active.Panel />
      </Box>
    </>
  );
}

export default function SettingsPage() {
  return (
    <PageContainer maxWidth={880}>
      <PageHeader title="Settings" subtitle={PAGE_PURPOSE.settings} />
      <Suspense fallback={null}>
        <SettingsTabs />
      </Suspense>
      <Typography variant="body2" color="text.secondary" sx={{ mt: 4 }}>
        Need to add a movie, show, disc or collection record by hand?{' '}
        <MuiLink component={Link} href="/admin">Open Catalog Records</MuiLink>
      </Typography>
    </PageContainer>
  );
}
