/**
 * Wishlist helpers — backed by backend/api/wishlist.py (GET list oldest
 * first, POST add, PUT /{id} edit, DELETE /{id}), the same endpoints the mobile app uses.
 */
import { api } from '../api/apiClient';
import { WishlistItem, WishlistItemInput } from '../../types/catalog/Wishlist.type';
import type { CatalogDisc } from '../../types/catalog/Disc.type';
import type { DiscFormat } from '../../types/catalog/Common.type';

export const WISHLIST_LIMITS = {
  title: 300,
  format: 40,
  year: 10,
  notes: 1000,
} as const;

/**
 * Client-side copy of the backend's WishlistItemIn rules. Returns field ->
 * message for every rule broken; an empty object means the input is valid.
 */
export function validateWishlistItem(input: WishlistItemInput): Partial<Record<keyof WishlistItemInput, string>> {
  const errors: Partial<Record<keyof WishlistItemInput, string>> = {};
  const title = input.title.trim();
  if (!title) errors.title = 'Title is required';
  else if (title.length > WISHLIST_LIMITS.title) errors.title = `Title must be at most ${WISHLIST_LIMITS.title} characters`;
  if (input.barcode && !/^\d{8,14}$/.test(input.barcode)) errors.barcode = 'Barcode must be 8–14 digits';
  if (input.imdbId && !/^tt\d+$/.test(input.imdbId)) errors.imdbId = 'IMDb ID must be "tt" followed by digits';
  if (input.format && input.format.length > WISHLIST_LIMITS.format) errors.format = `Format must be at most ${WISHLIST_LIMITS.format} characters`;
  if (input.year && input.year.length > WISHLIST_LIMITS.year) errors.year = `Year must be at most ${WISHLIST_LIMITS.year} characters`;
  if (input.notes && input.notes.length > WISHLIST_LIMITS.notes) errors.notes = `Notes must be at most ${WISHLIST_LIMITS.notes} characters`;
  return errors;
}

export async function listWishlist(): Promise<WishlistItem[]> {
  return api.get<WishlistItem[]>('/api/wishlist');
}

export async function addWishlistItem(data: WishlistItemInput): Promise<WishlistItem> {
  return api.post<WishlistItem>('/api/wishlist', data);
}

/** Replace an item's fields (a field left out is cleared); its id, added date and other clients' keys are kept. */
export async function updateWishlistItem(id: string, data: WishlistItemInput): Promise<WishlistItem> {
  return api.put<WishlistItem>(`/api/wishlist/${encodeURIComponent(id)}`, data);
}

export async function deleteWishlistItem(id: string): Promise<void> {
  await api.delete(`/api/wishlist/${encodeURIComponent(id)}`);
}

/** The disc format a free-text wishlist format ("Blu-ray", "4K", "dvd") names; undefined when unclear. */
export function wishlistDiscFormat(format?: string | null): DiscFormat | undefined {
  const text = (format ?? '').toLowerCase().replace(/[^a-z0-9]/g, '');
  if (!text) return undefined;
  if (text.includes('4k') || text.includes('uhd') || text.includes('ultrahd')) return 'UHD_BLURAY';
  if (text.includes('hddvd')) return 'HD_DVD';
  if (text.includes('bluray') || text === 'bd') return 'BLURAY';
  if (text.includes('laserdisc') || text === 'ld') return 'LASERDISC';
  if (text.includes('dvd')) return 'DVD';
  return undefined;
}

/** What the new-disc dialog starts with for "I bought it". */
export function wishlistDiscDraft(item: WishlistItem): Partial<CatalogDisc> {
  return {
    title: item.title,
    barcode: item.barcode || undefined,
    format: wishlistDiscFormat(item.format),
  };
}
