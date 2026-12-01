'use client';

import React, { Suspense } from 'react';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { Box, Tab, Tabs } from '@mui/material';
import { PageContainer, PageHeader } from '@/components/ui/PageHeader';
import { PAGE_PURPOSE } from '@/components/shell/navConfig';
import IngestSettingsTab from './_components/IngestSettingsTab';
import IngestWatcherSection from './_components/IngestWatcherSection';
import TapeSettingsTab from './_components/TapeSettingsTab';
import SecurityTab from './_components/SecurityTab';
import PhonesSection from './_components/PhonesSection';
import EpisodesSettingsTab from './_components/EpisodesSettingsTab';
import TmdbIdsSettingsSection from './_components/TmdbIdsSettingsSection';
import ConnectionsCard from './_components/ConnectionsCard';
import BackgroundJobsCard from './_components/BackgroundJobsCard';
import ExportSection from './_components/ExportSection';
import NotificationsSection from './_components/NotificationsSection';
import ServerSettingsSection from './_components/ServerSettingsSection';

/** What the app depends on, then what its background jobs did last. */
function StatusPanel() {
  return (
    <>
      <ConnectionsCard />
      <BackgroundJobsCard />
    </>
  );
}

/** The watcher's on/off switch, then the settings it runs with. */
function IngestPanel() {
  return (
    <>
      <IngestWatcherSection />
      <IngestSettingsTab />
    </>
  );
}

/** TMDB IDs first (episodes, artwork and matching need them), then episodes for all series. */
function MetadataPanel() {
  return (
    <>
      <TmdbIdsSettingsSection />
      <EpisodesSettingsTab />
    </>
  );
}

/** The passphrase, then the phones signed in with it. */
function SecurityPanel() {
  return (
    <>
      <SecurityTab />
      <PhonesSection />
    </>
  );
}

const SETTINGS_TABS = [
  { value: 'ingest', label: 'Ingest', Panel: IngestPanel },
  { value: 'tape', label: 'Tape', Panel: TapeSettingsTab },
  // The value stays 'episodes' so existing ?tab=episodes links keep working.
  { value: 'episodes', label: 'Metadata', Panel: MetadataPanel },
  { value: 'notifications', label: 'Notifications', Panel: NotificationsSection },
  { value: 'security', label: 'Security', Panel: SecurityPanel },
  { value: 'server', label: 'Server', Panel: ServerSettingsSection },
  { value: 'status', label: 'Status', Panel: StatusPanel },
  { value: 'export', label: 'Export', Panel: ExportSection },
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
        variant="scrollable"
        allowScrollButtonsMobile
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
    </PageContainer>
  );
}
