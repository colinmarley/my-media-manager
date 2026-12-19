"use client";

import React, { Suspense, useEffect, useState } from 'react';
import Link from 'next/link';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { Box, Button, ToggleButton, ToggleButtonGroup } from '@mui/material';
import { FolderOutlined, FolderSpecialOutlined, SettingsOutlined, ViewListOutlined } from '@mui/icons-material';
import ExtrasReviewPanel from '@/app/inbox/_components/ExtrasReviewPanel';
import IngressAutomationPanel from '@/app/inbox/_components/IngressAutomationPanel';
import IngressTriageGroups from '@/app/inbox/_components/IngressTriageGroups';
import IngressMissingFilesBanner from '@/app/inbox/_components/ingress/IngressMissingFilesBanner';
import PageHelp from '@/components/help/PageHelp';
import { PAGE_PURPOSE } from '@/components/shell/navConfig';
import { PageContainer, PageHeader } from '@/components/ui/PageHeader';
import useExtrasReviewStore from '@/store/useExtrasReviewStore';

/**
 * How the files are listed. "extras" (Rips to confirm) comes from the URL (`?view=extras`, kept
 * from when it held extras only); the other two are remembered.
 */
type ListView = 'list' | 'folders';
type InboxView = ListView | 'extras';
const VIEW_STORAGE_KEY = 'inbox.view';
const EXTRAS_VIEW = 'extras';

function readStoredView(): ListView {
  try {
    return window.localStorage.getItem(VIEW_STORAGE_KEY) === 'folders' ? 'folders' : 'list';
  } catch {
    return 'list';
  }
}

function InboxPage() {
  const router = useRouter();
  const pathname = usePathname();
  const showExtras = useSearchParams()?.get('view') === EXTRAS_VIEW;
  const [listView, setListView] = useState<ListView>('list');
  // Bumped when gone files are cleared or re-checked, so the list underneath reloads.
  const [reloadToken, setReloadToken] = useState(0);
  const extras = useExtrasReviewStore();
  const { load: loadExtras } = extras;

  useEffect(() => {
    setListView(readStoredView());
  }, []);

  // The count on the "Rips to confirm" button; the panel itself reloads when it opens.
  useEffect(() => {
    void loadExtras();
  }, [loadExtras]);

  const view: InboxView = showExtras ? EXTRAS_VIEW : listView;

  const changeView = (next: InboxView | null) => {
    if (!next || next === view) return;
    if (next === EXTRAS_VIEW) {
      router.replace(`${pathname}?view=${EXTRAS_VIEW}`, { scroll: false });
      return;
    }
    setListView(next);
    try {
      window.localStorage.setItem(VIEW_STORAGE_KEY, next);
    } catch {
      // Remembering the view is a convenience only.
    }
    if (showExtras) router.replace(pathname ?? '/inbox', { scroll: false });
  };

  const extrasCount = extras.items.length;

  return (
    <PageContainer>
      <PageHeader
        title="Inbox"
        subtitle={PAGE_PURPOSE.inbox}
        actions={(
          <Button variant="outlined" component={Link} href="/settings?tab=ingest" startIcon={<SettingsOutlined />}>
            Ingest settings
          </Button>
        )}
      />
      <PageHelp page="inbox" />
      <Box sx={{ display: 'flex', justifyContent: 'flex-end', mb: 2 }}>
        <ToggleButtonGroup
          exclusive size="small" value={view} aria-label="Which files are listed, and how"
          onChange={(_, next: InboxView | null) => changeView(next)}
          // Under 600 px the three choices wrap instead of pushing the page sideways.
          sx={{ flexWrap: 'wrap', maxWidth: '100%', justifyContent: 'flex-end' }}
        >
          <ToggleButton value="list"><ViewListOutlined fontSize="small" sx={{ mr: 0.75 }} />One list</ToggleButton>
          <ToggleButton value="folders"><FolderOutlined fontSize="small" sx={{ mr: 0.75 }} />Group by folder</ToggleButton>
          <ToggleButton value={EXTRAS_VIEW}>
            <FolderSpecialOutlined fontSize="small" sx={{ mr: 0.75 }} />
            Rips to confirm{extrasCount > 0 ? ` (${extrasCount.toLocaleString()})` : ''}
          </ToggleButton>
        </ToggleButtonGroup>
      </Box>
      {view === EXTRAS_VIEW ? (
        <ExtrasReviewPanel />
      ) : (
        <>
          <IngressMissingFilesBanner onChanged={() => setReloadToken((token) => token + 1)} />
          {/* Only one view mounts at a time: the flat list pages /queue/items, the grouped view pages /queue/groups. */}
          {view === 'list'
            ? <IngressAutomationPanel key={`list-${reloadToken}`} />
            : <IngressTriageGroups key={`folders-${reloadToken}`} />}
        </>
      )}
    </PageContainer>
  );
}

export default function InboxRoute() {
  return (
    <Suspense fallback={null}>
      <InboxPage />
    </Suspense>
  );
}
