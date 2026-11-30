'use client';

/**
 * "Rip next" on the Rip page: the discs flagged to be ripped next (from the phone app, or from
 * Discs & Tapes), oldest flag first, with where each one is stored so it can be fetched.
 * The flag is `ripQueuedAt` on the disc record; taking a disc off sends only that field.
 */
import React, { useState } from 'react';
import Link from 'next/link';
import {
  Alert, Card, CardContent, IconButton, List, ListItem, ListItemText, Tooltip, Typography,
} from '@mui/material';
import PlaylistRemoveIcon from '@mui/icons-material/PlaylistRemove';
import useDiscs from '@/hooks/catalog/useDiscs';
import { ripQueue, setRipQueued } from '@/service/catalog/DiscCatalogService';
import { useNotify } from '@/context/NotificationContext';
import { formatStorageLocation } from '@/utils/storageLocation';
import type { CatalogDisc } from '@/types/catalog/Disc.type';

export function queuedWhen(iso: string | null | undefined): string {
  if (!iso) return '';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleDateString([], { year: 'numeric', month: 'short', day: 'numeric' });
}

export default function RipNextList() {
  const { discs, loading, error, refetch } = useDiscs();
  const notify = useNotify();
  const [busyId, setBusyId] = useState<string | null>(null);
  const queue = ripQueue(discs);

  const remove = async (disc: CatalogDisc) => {
    setBusyId(disc.id);
    try {
      await setRipQueued(disc.id, false);
      notify(`Took "${disc.title}" off Rip next`, 'success');
      await refetch();
    } catch (e: unknown) {
      notify(e instanceof Error ? e.message : 'Could not change Rip next', 'error');
    } finally {
      setBusyId(null);
    }
  };

  // Nothing to show while loading or when the queue is empty: the page is about ripping.
  if (loading && discs.length === 0) return null;
  if (error) {
    return <Alert severity="warning" sx={{ mb: 2 }}>Could not load the Rip next list: {error}</Alert>;
  }
  if (queue.length === 0) return null;

  return (
    <Card variant="outlined" sx={{ mb: 3 }}>
      <CardContent sx={{ pb: 1 }}>
        <Typography variant="h6" component="h2">Rip next ({queue.length})</Typography>
        <Typography variant="body2" color="text.secondary">
          Discs flagged on the phone or in <Link href="/discs">Discs &amp; Tapes</Link>, oldest first.
        </Typography>
        <List dense aria-label="Rip next">
          {queue.map((disc) => {
            const where = formatStorageLocation(disc) || 'No location';
            const when = queuedWhen(disc.ripQueuedAt);
            return (
              <ListItem
                key={disc.id}
                divider
                disableGutters
                secondaryAction={(
                  <Tooltip title="Remove from Rip next">
                    <span>
                      <IconButton
                        edge="end" aria-label={`Remove ${disc.title} from Rip next`}
                        disabled={busyId === disc.id} onClick={() => void remove(disc)}
                      >
                        <PlaylistRemoveIcon />
                      </IconButton>
                    </span>
                  </Tooltip>
                )}
              >
                <ListItemText
                  primary={<Link href={`/discs/discs/${disc.id}`}>{disc.title}</Link>}
                  secondary={[disc.format, where, when ? `queued ${when}` : ''].filter(Boolean).join(' · ')}
                  sx={{ pr: 5, overflowWrap: 'anywhere' }}
                />
              </ListItem>
            );
          })}
        </List>
      </CardContent>
    </Card>
  );
}
