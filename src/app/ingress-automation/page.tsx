"use client";

import React, { useEffect, useState } from 'react';
import Link from 'next/link';
import { Box, Button, ToggleButton, ToggleButtonGroup } from '@mui/material';
import { FolderOutlined, SettingsOutlined, ViewListOutlined } from '@mui/icons-material';
import IngressAutomationPanel from '@/app/admin/_components/IngressAutomationPanel';
import IngressTriageGroups from '@/app/admin/_components/IngressTriageGroups';
import IngressMissingFilesBanner from '@/app/admin/_components/ingress/IngressMissingFilesBanner';
import { PageContainer, PageHeader } from '@/components/ui/PageHeader';

type InboxView = 'list' | 'folders';
const VIEW_STORAGE_KEY = 'inbox.view';

function readStoredView(): InboxView {
  try {
    return window.localStorage.getItem(VIEW_STORAGE_KEY) === 'folders' ? 'folders' : 'list';
  } catch {
    return 'list';
  }
}

const IngressAutomationPage: React.FC = () => {
  const [view, setView] = useState<InboxView>('list');
  // Bumped when gone files are cleared or re-checked, so the list underneath reloads.
  const [reloadToken, setReloadToken] = useState(0);

  useEffect(() => {
    setView(readStoredView());
  }, []);

  const changeView = (next: InboxView | null) => {
    if (!next) return;
    setView(next);
    try {
      window.localStorage.setItem(VIEW_STORAGE_KEY, next);
    } catch {
      // Remembering the view is a convenience only.
    }
  };

  return (
    <PageContainer>
      <PageHeader
        title="Queue & Review"
        subtitle="New files waiting to be filed: check the match, then accept, fix or set aside."
        actions={(
          <Button variant="outlined" component={Link} href="/settings?tab=ingest" startIcon={<SettingsOutlined />}>
            Watcher & ingest settings
          </Button>
        )}
      />
      <Box sx={{ display: 'flex', justifyContent: 'flex-end', mb: 2 }}>
        <ToggleButtonGroup
          exclusive size="small" value={view} aria-label="How the files are listed"
          onChange={(_, next: InboxView | null) => changeView(next)}
        >
          <ToggleButton value="list"><ViewListOutlined fontSize="small" sx={{ mr: 0.75 }} />One list</ToggleButton>
          <ToggleButton value="folders"><FolderOutlined fontSize="small" sx={{ mr: 0.75 }} />Group by folder</ToggleButton>
        </ToggleButtonGroup>
      </Box>
      <IngressMissingFilesBanner onChanged={() => setReloadToken((token) => token + 1)} />
      {/* Only one view mounts at a time: the flat list pages /queue/items, the grouped view pages /queue/groups. */}
      {view === 'list'
        ? <IngressAutomationPanel key={`list-${reloadToken}`} />
        : <IngressTriageGroups key={`folders-${reloadToken}`} />}
    </PageContainer>
  );
};

export default IngressAutomationPage;
