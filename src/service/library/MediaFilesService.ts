/**
 * The file inventory of one library title, and the actions the title detail page takes on
 * its files. Everything goes through the shared `api` wrapper (base /api/backend).
 *
 * The review flag and the canonical rename arrive with a later backend PR. Their callers
 * feature-detect with `isEndpointUnavailable`: a 404 / 405 means "this server has no such
 * route yet", and the UI hides or disables the action instead of failing.
 */
import { api, ApiError, apiErrorStatus } from '../api/apiClient';
import {
  ExtraTypeResult,
  InventoryScanStatus,
  MediaDetailResponse,
  MediaFile,
  MediaFileGroups,
  MediaFileSummary,
  RenameCanonicalResult,
  SourceKind,
  SourceRef,
  SourceTitleLink,
} from '../../types/library/MediaFile.type';

const enc = encodeURIComponent;

/** True when an error means the route does not exist on this backend (404 / 405). */
export function isEndpointUnavailable(error: unknown): boolean {
  const status = apiErrorStatus(error);
  return status === 404 || status === 405;
}

/** The server's own sentence for a refused file action (`detail.message`), else the error's text. */
export function fileActionErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    try {
      const detail = (JSON.parse(error.body) as { detail?: unknown }).detail;
      if (typeof detail === 'string' && detail) return detail;
      const message = (detail as { message?: unknown } | null)?.message;
      if (typeof message === 'string' && message) return message;
    } catch {
      // Not JSON: fall through to the plain text.
    }
  }
  return error instanceof Error ? error.message : 'Request failed';
}

export async function getMediaDetail(mediaType: string, mediaId: string): Promise<MediaDetailResponse> {
  return api.get<MediaDetailResponse>(`/api/catalog/media/${enc(mediaType)}/${enc(mediaId)}/detail`);
}

export type MediaFilesResponse = MediaFileGroups & {
  mediaId: string;
  mediaType: string;
  catalogType: string;
  summary: MediaFileSummary;
};

export async function getMediaFiles(mediaType: string, mediaId: string): Promise<MediaFilesResponse> {
  return api.get<MediaFilesResponse>(`/api/catalog/media/${enc(mediaType)}/${enc(mediaId)}/files`);
}

/** Connects a file to a disc or a tape (PATCH /media-files/{id}/link). */
export async function linkFile(fileId: string, source: SourceRef): Promise<MediaFile> {
  const body = source.kind === 'disc' ? { discId: source.id } : { tapeId: source.id };
  return api.patch<MediaFile>(`/api/catalog/media-files/${enc(fileId)}/link`, body);
}

export async function unlinkFile(fileId: string, kind: SourceKind): Promise<MediaFile> {
  const body = kind === 'disc' ? { discId: null } : { tapeId: null };
  return api.patch<MediaFile>(`/api/catalog/media-files/${enc(fileId)}/link`, body);
}

/** Runs `action` over every id, sequentially, and reports which ids failed. */
export async function forEachFile(
  fileIds: string[],
  action: (fileId: string) => Promise<unknown>,
): Promise<{ succeeded: string[]; failed: { id: string; error: unknown }[] }> {
  const succeeded: string[] = [];
  const failed: { id: string; error: unknown }[] = [];
  for (const id of fileIds) {
    try {
      await action(id);
      succeeded.push(id);
    } catch (error) {
      failed.push({ id, error });
    }
  }
  return { succeeded, failed };
}

/** Flags (or clears) a file for a second look. Later backend PR. */
export async function setFileReview(fileId: string, needsReview: boolean, note?: string): Promise<MediaFile> {
  const body: { needsReview: boolean; note?: string } = { needsReview };
  if (note !== undefined && note !== '') body.note = note;
  return api.patch<MediaFile>(`/api/catalog/media-files/${enc(fileId)}/review`, body);
}

/** Previews (dryRun) or applies the rename of a file to its canonical library path. Later backend PR. */
export async function renameToCanonical(fileId: string, dryRun: boolean): Promise<RenameCanonicalResult> {
  return api.post<RenameCanonicalResult>(
    `/api/catalog/media-files/${enc(fileId)}/rename-canonical?dryRun=${dryRun ? 'true' : 'false'}`,
    {},
  );
}

/** Forgets the record of a file that is gone from disk. The server refuses while the file is still there. */
export async function removeMissingFileRecord(fileId: string): Promise<{ deleted: string }> {
  return api.delete<{ deleted: string }>(`/api/catalog/media-files/${enc(fileId)}`);
}

/** What an extra should become: its type, its name (the title Jellyfin shows) and, for a show, where it belongs. */
export interface ExtraChange {
  category: string;
  /** Left out: the server's default name. */
  name?: string;
  scope?: 'series' | 'season';
  season?: number;
}

/**
 * Previews (dryRun) or applies an extra's type, name and place: the file moves into the Jellyfin
 * folder of its type (for a show, at series level or in a season), with its .nfo and subtitles.
 * Works for an extra, and turns an episode or an unclassified file of a show into one. The server
 * refuses with a readable reason (name taken, nothing would change, file missing).
 */
export async function changeExtraType(fileId: string, change: ExtraChange, dryRun: boolean): Promise<ExtraTypeResult> {
  return api.post<ExtraTypeResult>(
    `/api/catalog/media-files/${enc(fileId)}/extra-type?dryRun=${dryRun ? 'true' : 'false'}`,
    change,
    // Applying moves the file on disk.
    dryRun ? undefined : { timeoutMs: 0 },
  );
}

export type ScanStartResult = 'started' | 'already-running';

/** Starts an inventory scan. A 409 means one is already running, which is fine for callers. */
export async function triggerInventoryScan(): Promise<ScanStartResult> {
  try {
    await api.post('/api/library/inventory/scan', {});
    return 'started';
  } catch (error) {
    if (apiErrorStatus(error) === 409) return 'already-running';
    throw error;
  }
}

export async function getInventoryStatus(): Promise<InventoryScanStatus> {
  const response = await api.get<{ success?: boolean; data?: Partial<InventoryScanStatus> }>(
    '/api/library/inventory/status',
  );
  const data = response?.data ?? {};
  return { running: Boolean(data.running), phase: data.phase ?? null, counts: data.counts ?? {} };
}

/** The titles a disc or tape is linked to. */
export async function getSourceTitles(kind: SourceKind, id: string): Promise<SourceTitleLink[]> {
  const collection = kind === 'disc' ? 'discs' : 'tapes';
  const links = await api.get<SourceTitleLink[]>(`/api/catalog/${collection}/${enc(id)}/links`);
  return Array.isArray(links) ? links : [];
}

/** Every file in a grouped payload, in display order. */
export function flattenFileGroups(groups: MediaFileGroups | null | undefined): MediaFile[] {
  if (!groups) return [];
  return [
    ...(groups.main ?? []),
    ...(groups.versions ?? []),
    ...(groups.extras ?? []),
    ...(groups.other ?? []),
    ...(groups.seasons ?? []).flatMap((season) => [
      ...(season.episodes ?? []),
      ...(season.extras ?? []),
      ...(season.other ?? []),
    ]),
  ];
}

export const EMPTY_FILE_GROUPS: MediaFileGroups = { main: [], versions: [], extras: [], other: [], seasons: [] };

export const EMPTY_FILE_SUMMARY: MediaFileSummary = { fileCount: 0, totalSize: 0, missingCount: 0, unprobedCount: 0 };

const MediaFilesService = {
  getMediaDetail,
  getMediaFiles,
  linkFile,
  unlinkFile,
  forEachFile,
  setFileReview,
  renameToCanonical,
  triggerInventoryScan,
  getInventoryStatus,
  getSourceTitles,
  flattenFileGroups,
  isEndpointUnavailable,
};

export default MediaFilesService;
