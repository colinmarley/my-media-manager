'use client';

/**
 * /wishlist — the web counterpart of the mobile app's wishlist.
 * Lists items oldest first (the order GET /api/wishlist returns), adds and
 * edits via WishlistAddDialog, removes after a confirm through the shared
 * NotificationProvider, and "I bought it" opens the new-disc dialog filled in
 * from the item, removing the item once the disc is saved. See backend/api/wishlist.py.
 */

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Alert, Button, CircularProgress, IconButton, List, ListItem, ListItemText, Paper, Stack, Tooltip,
} from '@mui/material';
import DeleteIcon from '@mui/icons-material/Delete';
import EditIcon from '@mui/icons-material/Edit';
import ShoppingBagOutlined from '@mui/icons-material/ShoppingBagOutlined';
import { useConfirm, useNotify } from '@/context/NotificationContext';
import { deleteWishlistItem, listWishlist, wishlistDiscDraft } from '@/service/catalog/WishlistService';
import DiscEditDialog from '@/app/discs/_components/DiscEditDialog';
import { WishlistItem } from '@/types/catalog/Wishlist.type';
import WishlistAddDialog from './_components/WishlistAddDialog';
import { PageContainer, PageHeader } from '@/components/ui/PageHeader';
import EmptyState from '@/components/ui/EmptyState';
import { PAGE_PURPOSE } from '@/components/shell/navConfig';

function describeItem(item: WishlistItem): string {
  return [item.format, item.year, item.barcode, item.imdbId].filter(Boolean).join(' · ');
}

export default function WishlistPage() {
  const notify = useNotify();
  const confirm = useConfirm();
  const [items, setItems] = useState<WishlistItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [addOpen, setAddOpen] = useState(false);
  const [editing, setEditing] = useState<WishlistItem | null>(null);
  // The item being bought: the new-disc dialog is open for it.
  const [buying, setBuying] = useState<WishlistItem | null>(null);
  // Memoized: the dialog refills its fields whenever this object changes.
  const buyingDraft = useMemo(() => (buying ? wishlistDiscDraft(buying) : null), [buying]);

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError('');
    try {
      setItems(await listWishlist());
    } catch (e: unknown) {
      setLoadError(e instanceof Error ? e.message : 'Failed to load wishlist');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  const handleRemove = async (item: WishlistItem) => {
    const ok = await confirm({
      title: 'Remove from wishlist?',
      message: `"${item.title}" will be removed from your wishlist.`,
      confirmLabel: 'Remove',
    });
    if (!ok) return;
    try {
      await deleteWishlistItem(item.id);
      setItems((prev) => prev.filter((i) => i.id !== item.id));
      notify(`Removed "${item.title}"`, 'success');
    } catch (e: unknown) {
      notify(e instanceof Error ? e.message : 'Failed to remove wishlist item', 'error');
    }
  };

  const handleBought = async (item: WishlistItem, discTitle: string) => {
    try {
      await deleteWishlistItem(item.id);
      setItems((prev) => prev.filter((i) => i.id !== item.id));
      notify(`Added "${discTitle}" to your discs and took it off your wishlist`, 'success');
    } catch (e: unknown) {
      notify(
        `Added "${discTitle}" to your discs, but it could not be taken off your wishlist: ${e instanceof Error ? e.message : 'unknown error'}`,
        'error',
      );
    }
  };

  return (
    <PageContainer>
      <PageHeader
        title="Wishlist"
        subtitle={PAGE_PURPOSE.wishlist}
        actions={<Button variant="contained" onClick={() => { setEditing(null); setAddOpen(true); }}>Add</Button>}
      />

      {loading && <CircularProgress />}
      {!loading && loadError && (
        <Alert severity="error" action={<Button color="inherit" size="small" onClick={load}>Retry</Button>}>
          {loadError}
        </Alert>
      )}
      {!loading && !loadError && items.length === 0 && (
        <EmptyState
          title="Your wishlist is empty"
          description="Keep a list of the movies and shows you want to buy, so you have it with you in a shop."
          action={<Button variant="contained" onClick={() => { setEditing(null); setAddOpen(true); }}>Add a title</Button>}
        />
      )}
      {!loading && !loadError && items.length > 0 && (
        <Paper variant="outlined">
          <List aria-label="Wishlist items">
            {items.map((item) => (
              <ListItem key={item.id} divider sx={{ flexWrap: 'wrap', columnGap: 1 }}>
                <ListItemText
                  primary={item.title}
                  secondary={[describeItem(item), item.notes].filter(Boolean).join(' — ') || undefined}
                  sx={{ minWidth: 0, flex: '1 1 200px', overflowWrap: 'anywhere' }}
                />
                <Stack direction="row" spacing={0.5} alignItems="center" sx={{ ml: 'auto' }}>
                  <Button
                    size="small" variant="outlined" startIcon={<ShoppingBagOutlined />}
                    aria-label={`I bought ${item.title}`} onClick={() => setBuying(item)}
                  >
                    I bought it
                  </Button>
                  <Tooltip title="Edit">
                    <IconButton aria-label={`Edit ${item.title}`} onClick={() => { setEditing(item); setAddOpen(true); }}>
                      <EditIcon />
                    </IconButton>
                  </Tooltip>
                  <Tooltip title="Remove">
                    <IconButton edge="end" aria-label={`Remove ${item.title}`} onClick={() => handleRemove(item)}>
                      <DeleteIcon />
                    </IconButton>
                  </Tooltip>
                </Stack>
              </ListItem>
            ))}
          </List>
        </Paper>
      )}

      <WishlistAddDialog
        open={addOpen}
        item={editing}
        onClose={() => { setAddOpen(false); setEditing(null); }}
        onSaved={(saved) => {
          if (editing) {
            setItems((prev) => prev.map((i) => (i.id === saved.id ? saved : i)));
            notify(`Saved "${saved.title}"`, 'success');
          } else {
            setItems((prev) => [...prev, saved]);
            notify(`Added "${saved.title}" to your wishlist`, 'success');
          }
        }}
      />
      <DiscEditDialog
        open={!!buying}
        initial={buyingDraft}
        allowAddAnother={false}
        onClose={() => setBuying(null)}
        onSaved={(disc) => { if (buying) void handleBought(buying, disc.title); }}
      />
    </PageContainer>
  );
}
