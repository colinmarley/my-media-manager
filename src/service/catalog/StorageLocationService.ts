/**
 * Boxes and binders (the Shelves page). A location exists as soon as a disc or tape names it;
 * its name, capacity and notes are optional. Routes: backend api/storage_locations.py, the same
 * ones the mobile app uses.
 */
import { api } from '../api/apiClient';
import { StorageType } from '@/types/catalog/Common.type';
import { STORAGE_ID_PATTERN } from '@/utils/storageLocation';

export interface StorageLocation {
  storageType: StorageType;
  storageId: string;
  name: string | null;
  capacity: number | null;
  notes: string | null;
  discCount: number;
  tapeCount: number;
  itemCount: number;
}

export interface LocationMeta {
  name?: string;
  capacity?: number;
  notes?: string;
}

const path = (type: StorageType, id: string) => `/api/storage-locations/${type}/${encodeURIComponent(id)}`;

export function listLocations(): Promise<StorageLocation[]> {
  return api.get<StorageLocation[]>('/api/storage-locations');
}

/** Also how an empty box or binder is made: saving its details gives it a place on the list. */
export function saveLocationMeta(type: StorageType, id: string, meta: LocationMeta): Promise<LocationMeta> {
  return api.put<LocationMeta>(path(type, id), meta);
}

/** Forgets the name, capacity and notes. An empty location disappears; one with items stays. */
export function deleteLocationMeta(type: StorageType, id: string): Promise<unknown> {
  return api.delete(path(type, id));
}

/** Gives the location another ID and moves every disc and tape in it along. */
export function renameLocation(type: StorageType, id: string, newId: string): Promise<{ moved: number; to: string }> {
  return api.post<{ moved: number; to: string }>(`${path(type, id)}/rename`, { newId });
}

/** The next unused MED#### ID, counting across boxes and binders so no two share a number. */
export function nextStorageId(locations: Pick<StorageLocation, 'storageId'>[]): string {
  const used = locations
    .map((location) => location.storageId.trim().toUpperCase())
    .filter((id) => STORAGE_ID_PATTERN.test(id))
    .map((id) => Number(id.slice(3)));
  const next = (used.length ? Math.max(...used) : 0) + 1;
  return `MED${String(Math.min(next, 9999)).padStart(4, '0')}`;
}

/** What a label's QR code holds; the mobile app's scanner reads the same text. */
export function locationQrText(type: StorageType, id: string): string {
  return `mmm-location:${type}:${id}`;
}

export function locationHref(type: StorageType, id: string): string {
  return `/shelves/${type.toLowerCase()}/${encodeURIComponent(id)}`;
}

/** "box" / "binder" in a URL back to the stored type; null for anything else. */
export function storageTypeFromRoute(value: string | undefined): StorageType | null {
  if (value?.toLowerCase() === 'box') return 'Box';
  if (value?.toLowerCase() === 'binder') return 'Binder';
  return null;
}

/** "12 of 40" when the capacity is known, else the count alone. */
export function fillLabel(location: Pick<StorageLocation, 'itemCount' | 'capacity'>): string {
  const items = `${location.itemCount} ${location.itemCount === 1 ? 'item' : 'items'}`;
  return location.capacity ? `${location.itemCount} of ${location.capacity}` : items;
}
