/**
 * Search/create helpers for the physical disc catalog, used by the disc-ripper
 * "link to catalog disc" flow. Complements CatalogService (which handles
 * get/update/delete-by-id) with the search and server-generated-id create
 * endpoints added for cross-service linking (see backend/api/catalog.py).
 */
import { api } from '../api/apiClient';
import { CatalogDisc, CatalogRelease } from '../../types/catalog/Disc.type';
import type { StoredRip } from '../../types/disc-ripper/DiscRipper.type';

/** Earlier rips of the disc with this fingerprint; empty when none or the lookup fails. */
export async function findRipsByFingerprint(fingerprint: string): Promise<StoredRip[]> {
  if (!fingerprint) return [];
  try {
    return await api.get<StoredRip[]>(`/api/rips?fingerprint=${encodeURIComponent(fingerprint)}`);
  } catch {
    return [];
  }
}

/**
 * The stored rips of one season of a show, each with the titles it declared
 * (so the episodes other discs already produced are known). Matched on the
 * TMDB series id or the IMDb id the rips were started with; empty when the
 * show has neither, has no rips, or the lookup fails.
 */
export async function findSeasonRips(query: {
  tmdbId?: number | null; imdbId?: string | null; season: number;
}): Promise<StoredRip[]> {
  const imdbId = query.imdbId?.trim();
  if (query.tmdbId == null && !imdbId) return [];
  try {
    const rips = await api.get<StoredRip[]>('/api/rips?limit=500');
    const matching = (Array.isArray(rips) ? rips : []).filter((rip) =>
      rip.mediaType !== 'movie'
      && rip.season === query.season
      && ((query.tmdbId != null && rip.tmdbId === query.tmdbId) || (!!imdbId && rip.imdbId === imdbId)));
    const detailed = await Promise.all(matching.map(async (rip) => {
      try {
        return await api.get<StoredRip>(`/api/rips/${encodeURIComponent(rip.id)}`);
      } catch {
        return null;
      }
    }));
    return detailed.filter((rip): rip is StoredRip => rip != null);
  } catch {
    return [];
  }
}

export async function getDisc(id: string): Promise<CatalogDisc | null> {
  try {
    return await api.get<CatalogDisc>(`/api/catalog/discs/${encodeURIComponent(id)}`);
  } catch {
    return null;
  }
}

export async function searchDiscs(params: { title?: string; barcode?: string }): Promise<CatalogDisc[]> {
  if (!params.title && !params.barcode) return [];
  const query = new URLSearchParams();
  if (params.title) query.set('title', params.title);
  if (params.barcode) query.set('barcode', params.barcode);
  try {
    return await api.get<CatalogDisc[]>(`/api/catalog/discs/search?${query.toString()}`);
  } catch (e) {
    console.error('Error searching discs:', e);
    return [];
  }
}

export async function createDisc(data: Partial<CatalogDisc>): Promise<CatalogDisc> {
  return api.post<CatalogDisc>('/api/catalog/discs', data);
}

/**
 * Create or REPLACE the whole record: fields not sent (photos the phone added) are lost.
 * Editing an existing disc uses `mergeDisc` instead.
 */
export async function updateDisc(id: string, data: Partial<CatalogDisc>): Promise<CatalogDisc> {
  return api.put<CatalogDisc>(`/api/catalog/discs/${id}`, { ...data, id });
}

export async function deleteDisc(id: string): Promise<void> {
  await api.delete(`/api/catalog/discs/${id}`);
}

/**
 * Change only the fields given; everything else on the record is kept, and a field sent
 * as null is cleared. A disc deleted in the meantime is an error ("no longer in the
 * catalog"), never a new record.
 */
export async function mergeDisc(id: string, data: Partial<CatalogDisc>): Promise<CatalogDisc> {
  return api.put<CatalogDisc>(`/api/catalog/discs/${encodeURIComponent(id)}?merge=true`, data);
}

// ── "Rip next" queue (ripQueuedAt on the disc record, shared with the phone app) ──

/** Discs flagged to be ripped next, oldest flag first. */
export function ripQueue(discs: CatalogDisc[]): CatalogDisc[] {
  return discs
    .filter((disc) => Boolean(disc.ripQueuedAt))
    .sort((a, b) => (a.ripQueuedAt ?? '').localeCompare(b.ripQueuedAt ?? '') || a.title.localeCompare(b.title));
}

/** Add a disc to "Rip next" (now) or take it off; only ripQueuedAt is sent, so nothing else is overwritten. */
export async function setRipQueued(id: string, queued: boolean, now: Date = new Date()): Promise<CatalogDisc> {
  return mergeDisc(id, { ripQueuedAt: queued ? now.toISOString() : null });
}

// ── Releases (the box or case a disc came in)───────────────────────────────

/** Boxes and cases by name, for a disc from a box that is already catalogued. */
export async function searchReleases(title: string): Promise<Pick<CatalogRelease, 'id' | 'title'>[]> {
  if (!title.trim()) return [];
  try {
    return await api.get<Pick<CatalogRelease, 'id' | 'title'>[]>(
      `/api/catalog/disc-sets?title=${encodeURIComponent(title.trim())}`,
    );
  } catch {
    return [];
  }
}

/** A box in a picker: its name, and how many discs are already in it. */
export type ReleaseOption = Pick<CatalogRelease, 'id' | 'title'> & { discCount?: number };

/** Boxes by name with their disc counts, so two boxes with one name can be told apart. */
export async function searchBoxes(title: string): Promise<ReleaseOption[]> {
  if (!title.trim()) return [];
  try {
    return await api.get<ReleaseOption[]>(
      `/api/catalog/releases?include_loose=false&limit=50&title=${encodeURIComponent(title.trim())}`,
    );
  } catch {
    return [];
  }
}

export async function getRelease(id: string): Promise<CatalogRelease | null> {
  try {
    return await api.get<CatalogRelease>(`/api/catalog/releases/${encodeURIComponent(id)}`);
  } catch {
    return null;
  }
}

/** Create a release together with its first disc(s). */
export async function createRelease(
  data: Omit<Partial<CatalogRelease>, 'discs'> & { discs: Partial<CatalogDisc>[] },
): Promise<CatalogRelease> {
  return api.post<CatalogRelease>('/api/catalog/releases', data);
}

export async function updateRelease(id: string, data: Partial<CatalogRelease>): Promise<CatalogRelease> {
  return api.put<CatalogRelease>(`/api/catalog/releases/${encodeURIComponent(id)}`, data);
}
