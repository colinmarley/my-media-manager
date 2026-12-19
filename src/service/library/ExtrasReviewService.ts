import { api } from '@/service/api/apiClient';
import {
  ConfirmResult,
  ExtraCategoryInfo,
  ExtraPlaybackInfo,
  HeldItemUpdate,
  PendingExtra,
} from '@/types/library/ExtrasReview.type';

const enc = encodeURIComponent;

const ExtrasReviewService = {
  /** Each type of extra with its label and Jellyfin folder, in display order. */
  listCategoryInfo(): Promise<ExtraCategoryInfo[]> {
    return api.get<ExtraCategoryInfo[]>('/api/media/extras/category-info');
  },

  /** Held rip titles first (one disc's titles together, in disc order), then older extras rows. */
  listPending(): Promise<PendingExtra[]> {
    return api.get<PendingExtra[]>('/api/media/extras/pending');
  },

  /** Saves a change and answers with the item as it now stands, `proposedPath` included. */
  update(id: string, updates: HeldItemUpdate): Promise<PendingExtra> {
    // Confirming files the title: moving a big file can take a while.
    return api.patch<PendingExtra>(`/api/media/extras/${enc(id)}`, updates, updates.confirmed ? { timeoutMs: 0 } : undefined);
  },

  /** Confirms and files several held titles; each answers on its own. */
  confirmMany(ids: string[]): Promise<{ results: ConfirmResult[] }> {
    return api.post<{ results: ConfirmResult[] }>('/api/media/extras/confirm', { ids }, { timeoutMs: 0 });
  },

  /** Twelve frames of a held ripped title as one image (same-origin proxy, so the session cookie goes with it). */
  contactSheetUrl(id: string): string {
    return `/api/backend/api/media/extras/${enc(id)}/contact-sheet`;
  },

  /** A held title's length and audio tracks, for the player. */
  playbackInfo(id: string): Promise<ExtraPlaybackInfo> {
    return api.get<ExtraPlaybackInfo>(`/api/media/extras/${enc(id)}/playback-info`);
  },

  /**
   * A held title transcoded for the browser, from `startSeconds` with audio track `audio`.
   * The stream cannot be seeked past what has arrived, so a jump asks for a new URL.
   */
  previewUrl(id: string, startSeconds = 0, audio = 0): string {
    const start = Math.max(0, Math.round(startSeconds * 10) / 10);
    return `/api/backend/api/media/extras/${enc(id)}/preview?start=${start}&audio=${audio}`;
  },
};

export default ExtrasReviewService;
