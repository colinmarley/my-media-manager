import { api } from '@/service/api/apiClient';
import { ApiTimeoutError } from '@/service/api/apiErrors';
import { INGRESS_TIMEOUT_ERROR_NAME } from './ingressQueueModel';

export interface IngressWatcherStatus {
  is_running: boolean;
  watched_paths: string[];
  pending_count: number;
  queue_count: number;
  processed_event_count: number;
  process_existing_queued?: number;
  process_existing_started?: boolean;
  initial_queue?: {
    in_progress: boolean;
    scanned_files: number;
    queued_files: number;
    started_at?: number | null;
    completed_at?: number | null;
    last_file?: string | null;
    last_error?: string | null;
  };
}

export interface StartWatcherOptions {
  usePolling?: boolean;
  recursive?: boolean;
  processExistingFiles?: boolean;
}

/** Open rows whose file is no longer in the ingest folder. `items` is capped; `total` is not. */
export interface MissingQueueFiles {
  total: number;
  items: Array<{ id: string; file_path: string; file_name: string; status: string; missing_since: string | null }>;
}

/**
 * Whether queued files are matched and filed automatically right now. Stopping the watcher
 * pauses it (`watcher_stopped`); `watcher_not_running` is a watcher that should run but is down;
 * `auto_process_disabled` is the server setting. Manual actions work either way.
 */
export interface IngressProcessingState {
  active: boolean;
  reason: 'watcher_stopped' | 'watcher_not_running' | 'auto_process_disabled' | null;
}

export interface IngressQueueStatus {
  total: number;
  counts: Record<string, number>;
  recent: Array<Record<string, any>>;
  /** Missing on older backends. */
  processing?: IngressProcessingState;
  /** Items whose latest state could not be saved to the database yet. */
  unsaved?: number;
}

export type QueueClassificationOverride = 'auto' | 'main_feature' | 'special_feature' | 'alternate_version';

export interface IngressQueueItem {
  id: string;
  file_path: string;
  file_name: string;
  /** Ingress root the file was found under. */
  ingress_path?: string | null;
  status: string;
  confidence_score?: number;
  attempts: number;
  last_error?: string;
  assignment_id?: string;
  queued_at: number;
  processed_at?: number;
  media_duration_ms?: number | null;
  /**
   * Where the file would go, relative to the library root (absolute once it has
   * been organized). Empty while nothing resolves a destination: the file then
   * stays in its source folder.
   */
  proposed_path?: string | null;
  classification_override?: QueueClassificationOverride | null;
  is_alternate_version?: boolean;
  version_number?: number;
  special_feature_number?: number;
  best_match?: IngressMatchCandidate;
  /** Top-5 scored candidates the matcher considered (best first). */
  match_candidates?: IngressMatchCandidate[];
  parsed_info?: {
    title?: string;
    year?: number;
    media_type?: string;
    season?: number;
    episode?: number;
    /** Last episode of a multi-episode file (S01E11-E12 → 12). */
    episode_end?: number | null;
    quality?: string;
    classification_hint?: string;
    is_companion?: boolean;
    imdb_id?: string | null;
    tmdb_id?: string | null;
    title_source?: string | null;
    /** How well the filename parsed (0–100); independent of whether a match was found. */
    parse_quality?: number;
    /** Why the item was held for review (no match / ambiguous / below threshold). */
    review_reason?: string;
    ambiguous_match?: boolean;
    parse_notes?: string[];
    /** The Jev answer for this file, when the classifier has produced one. */
    ai_classification?: IngressAIClassification;
    /** Set when the model ran and failed, so "no answer" can say why. */
    ai_classification_failed?: string;
    /** What reading the file itself said about the proposed match (services/content_verifier.py). */
    content_verification?: IngressContentVerification;
  };
}

/** The match a content check judged, or a correction it proposes. */
export interface IngressContentClaim {
  title?: string | null;
  year?: number | null;
  media_type?: string | null;
  season?: number | null;
  episode?: number | null;
  episode_title?: string | null;
}

/**
 * Result of checking a file's content (on-screen title, credits, dialogue) against its proposed match,
 * at the shape `parsed_info["content_verification"]` carries. Advisory: it never changes the item.
 * `partial` = the series is confirmed but the episode could not be checked.
 */
export interface IngressContentVerification {
  verdict: 'confirm' | 'veto' | 'suggest' | 'partial' | 'no_evidence';
  /** The match that was judged; null when the item had none. A different match now means the result is stale. */
  claim?: IngressContentClaim | null;
  suggested?: IngressContentClaim | null;
  /** One line per thing that was read, in plain words. */
  evidence?: string[];
  dialogue_source?: string | null;
  frames?: number;
  took_s?: number;
  /** Epoch seconds. */
  verified_at?: number;
}

export interface IngressScoreBreakdownEntry {
  rule: string;
  points: number;
  note?: string;
}

export interface IngressMatchCandidate {
  title?: string;
  year?: number;
  media_type?: string;
  season?: number;
  episode?: number;
  source?: string;
  imdb_id?: string | null;
  media_id?: string;
  confidence_score?: number;
  match_reason?: string;
  score_breakdown?: IngressScoreBreakdownEntry[];
}

/**
 * The Jev ingest classifier's answer, at exactly the shape `parsed_info["ai_classification"]` carries
 * (services/ingest_ai_classifier.py, feat/jev-ingest-decisions). Triage only reads it: it never
 * produces one, and a manual `classification_override` always outranks it.
 */
export interface IngressAIClassification {
  label: 'main_feature' | 'alternate_version' | 'special_feature';
  /** 0-1, as the model reported it. */
  confidence: number;
  probabilities?: Record<string, number>;
  model?: string;
  group_size?: number;
  latency_ms?: number;
  /** Epoch seconds, as the classifier stamps it. */
  classified_at?: number;
  demoted_from_main?: boolean;
}

/** Per-group roll-up of the Jev answers among that group's triageable items (issue #36). */
export interface IngressGroupAiSummary {
  answered: number;
  missing: number;
  agree: number;
  conflict: number;
  /** The weakest answer in the group: what an "accept ≥ threshold" would have to clear. */
  min_confidence: number | null;
}

/** How those answers were produced, and the floor a bulk accept cannot go under. */
export interface IngressAiSettings {
  mode: 'off' | 'shadow' | 'assist';
  min_confidence: number;
}

export type QueueGroupBy = 'parsed_title' | 'source_folder';

/** Keys a group row back to the rows it groups (matches `group_key` in GET /queue/groups). */
export interface IngressQueueGroupKey {
  media_type: string;
  ingress_path: string;
  title?: string | null;
  source_folder?: string | null;
}

export interface IngressQueueGroup {
  group_key: IngressQueueGroupKey;
  media_type: string;
  ingress_path: string;
  title: string | null;
  source_folder: string | null;
  item_count: number;
  matching_count: number;
  status_counts: Record<string, number>;
  confidence_min: number | null;
  confidence_max: number | null;
  ai_summary?: IngressGroupAiSummary;
  first_queued_at: number | string | null;
  last_queued_at: number | string | null;
  preview_items: IngressQueueItem[];
}

export interface IngressQueueGroupsResult {
  groups: IngressQueueGroup[];
  total_groups: number;
  total_items: number;
  status_counts: Record<string, number>;
  /** Absent only from a backend predating issue #36; the UI treats that as mode "off". */
  ai?: IngressAiSettings;
  group_by: QueueGroupBy;
  limit: number;
  offset: number;
  preview_size: number;
}

export type IngressBulkAction = 'accept' | 'ignore' | 'retry' | 'classify';

export interface IngressBulkResultRow {
  item_id: string;
  action: string;
  status: 'succeeded' | 'failed' | 'skipped';
  item_status?: string | null;
  error?: string | null;
}

export interface IngressBulkResult {
  batch_id: string;
  action: string;
  requested: number;
  succeeded: number;
  failed: number;
  skipped: number;
  group_truncated?: boolean;
  group_limit?: number;
  /** The threshold items were really gated on: the requested one, raised to the configured floor. */
  confidence_floor?: number | null;
  results: IngressBulkResultRow[];
}

/** Either `itemIds` (explicit rows) or `group` (the whole group, server-side) drives the batch. */
export interface IngressBulkRequest {
  action: IngressBulkAction;
  itemIds?: string[];
  excludeItemIds?: string[];
  group?: IngressQueueGroupKey;
  statuses?: string[];
  classification?: QueueClassificationOverride;
  /** issue #36: accept only items whose Jev answer reaches this 0-1 confidence. */
  min_confidence?: number | null;
}

/**
 * What one on-demand folder classification stored. `refresh_ai_classification` answers a whole folder
 * group keyed by queue item id, while a plain listing answers by array — one entry per file answered.
 */
export interface IngressAIClassifyAnswer {
  item_id?: string;
  file_name?: string;
  label?: string;
  confidence?: number;
  error?: string | null;
}

export interface IngressAIClassifyResult {
  mode: 'off' | 'shadow' | 'assist' | string;
  classifications: IngressAIClassifyAnswer[] | Record<string, IngressAIClassifyAnswer>;
}

export interface QueueManualAssignPayload {
  itemId: string;
  mediaType: 'movie' | 'episode';
  title: string;
  year?: number;
  source?: string;
  imdbId?: string;
  mediaId?: string;
  legacyMediaId?: string;
  rawData?: Record<string, unknown>;
  posterUrl?: string;
  season?: number;
  episode?: number;
  /** Last episode of a multi-episode file; null for a single episode. */
  episodeEnd?: number | null;
  unknownEpisode?: boolean;
  organizeNow?: boolean;
}

export interface QueueItemStatus {
  status: string;
  confidence?: number;
  title?: string;
  queue_item_id: string;
}

/** What /queue/add-files did with each file it was sent. */
export interface IngressAddFilesResult {
  added?: unknown[];
  skipped?: unknown[];
  errors?: Array<{ reason: string }>;
}

export interface IngressConfig {
  defaultIngressPaths: string[];
  autoProcessEnabled: boolean;
  autoProcessIntervalSeconds: number;
  autoAssignThreshold: number;
  autoOrganizeEnabled: boolean;
  fileStabilityWaitSeconds: number;
  debounceSeconds: number;
  jellyfinDestBase: string;
  defaultMetadataSource: 'library_then_omdb' | 'omdb_only' | 'tmdb_only' | 'library_only';
}

class IngressAutomationService {
  private readonly baseUrl: string;

  constructor() {
    // Under the backend proxy (/api/backend), like every client call.
    this.baseUrl = '/api/ingress';
  }

  /**
   * A group-scoped batch (#35) walks up to the backend's `MAX_GROUP_ITEMS` rows through the same
   * organize/record path a single accept takes, so it cannot share the budget a read gets: the client
   * used to give up at 15s and roll its optimistic row back as if nothing had happened while the
   * server kept applying the batch. Named `IngressTimeoutError` so the caller can tell "outcome
   * unknown" from "never applied" and reload instead of reverting.
   */
  private static readonly BULK_REQUEST_TIMEOUT_MS = 120000;

  private static readonly REQUEST_TIMEOUT_MS = 15000;

  /**
   * A folder classification walks every file in the folder through the local model, so it gets the same
   * long budget as a bulk batch instead of the 15s a normal admin read uses. The triage UI keeps the
   * rest of the page usable while it runs.
   */
  // Longer than the backend's 150 s decider timeout, so a slow CPU decider fails there with a reason.
  private static readonly AI_CLASSIFY_REQUEST_TIMEOUT_MS = 180000;

  /** A content check reads dozens of frames and, for an episode, asks the CPU decider: minutes, not seconds. */
  private static readonly CONTENT_VERIFY_REQUEST_TIMEOUT_MS = 600000;

  /**
   * One ingress call through the shared client. A failed call is an ApiError whose message is the
   * backend's `detail` (or a plain-text body as sent); the client's time limit becomes an
   * `IngressTimeoutError`, since the backend may still be applying the request.
   */
  private async request(
    path: string,
    init?: { method?: 'POST' | 'PUT'; body?: unknown },
    timeoutMs = IngressAutomationService.REQUEST_TIMEOUT_MS,
  ): Promise<any> {
    try {
      const response = await api.request(`${this.baseUrl}${path}`, {
        method: init?.method,
        json: init?.body,
        timeoutMs,
        errorMessage: (status, body) => body || `Ingress request failed: ${status}`,
      });
      return response.data;
    } catch (error) {
      if (error instanceof ApiTimeoutError) {
        const timeoutError = new Error('Ingress request timed out. The backend may still be working.');
        timeoutError.name = INGRESS_TIMEOUT_ERROR_NAME;
        throw timeoutError;
      }
      throw error;
    }
  }

  async getConfig(): Promise<IngressConfig> {
    const result = await this.request('/config');
    return result.data;
  }

  async getWatcherStatus(): Promise<IngressWatcherStatus> {
    const result = await this.request('/watcher/status');
    return result.data;
  }

  async startWatcher(
    ingressPaths: string[] = [],
    options: StartWatcherOptions = {}
  ): Promise<IngressWatcherStatus> {
    const result = await this.request('/watcher/start', {
      method: 'POST',
      body: { ingressPaths, ...options },
    });
    return result.data;
  }

  async stopWatcher(): Promise<IngressWatcherStatus> {
    const result = await this.request('/watcher/stop', {
      method: 'POST',
    });
    return result.data;
  }

  async getQueueStatus(): Promise<IngressQueueStatus> {
    const result = await this.request('/queue/status');
    return result.data;
  }

  async getQueueItems(status?: string): Promise<IngressQueueItem[]> {
    const query = status ? `?status=${encodeURIComponent(status)}` : '';
    const result = await this.request(`/queue/items${query}`);
    return result.data.items;
  }

  async getQueueGroups(options: {
    groupBy?: QueueGroupBy;
    statuses?: string[];
    q?: string;
    limit?: number;
    offset?: number;
    previewSize?: number;
  } = {}): Promise<IngressQueueGroupsResult> {
    const params = new URLSearchParams();
    if (options.statuses?.length) params.set('status', options.statuses.join(','));
    if (options.q) params.set('q', options.q);
    if (options.groupBy) params.set('groupBy', options.groupBy);
    if (options.limit !== undefined) params.set('limit', String(options.limit));
    if (options.offset) params.set('offset', String(options.offset));
    if (options.previewSize !== undefined) params.set('previewSize', String(options.previewSize));
    const query = params.toString();
    const result = await this.request(`/queue/groups${query ? `?${query}` : ''}`);
    return result.data;
  }

  async bulkQueueAction(payload: IngressBulkRequest): Promise<IngressBulkResult> {
    const result = await this.request(
      '/queue/bulk',
      {
        method: 'POST',
        body: payload,
      },
      IngressAutomationService.BULK_REQUEST_TIMEOUT_MS
    );
    return result.data;
  }

  /**
   * POST /api/ingress/queue/ai-classify: ask the Jev classifier for this folder's answers now, whatever
   * the configured mode. One item id is enough — the classifier answers the whole folder and stores each
   * answer at `parsed_info.ai_classification`. 503 `INGEST_AI_NOT_CONFIGURED` reaches the caller as a
   * normal error so triage can say "no classifier on this backend" rather than failing the row.
   */
  async classifyQueueItemWithAI(itemId: string): Promise<IngressAIClassifyResult> {
    const result = await this.request(
      '/queue/ai-classify',
      {
        method: 'POST',
        body: { itemId },
      },
      IngressAutomationService.AI_CLASSIFY_REQUEST_TIMEOUT_MS
    );
    return result.data;
  }

  /**
   * POST /api/ingress/queue/content-verify: check this item's proposed match against the file itself now.
   * The result is stored at `parsed_info.content_verification`; nothing else about the item changes.
   */
  async verifyQueueItemContent(itemId: string): Promise<IngressContentVerification> {
    const result = await this.request(
      '/queue/content-verify',
      {
        method: 'POST',
        body: { itemId },
      },
      IngressAutomationService.CONTENT_VERIFY_REQUEST_TIMEOUT_MS
    );
    return result.data.verification;
  }

  /**
   * POST /api/ingress/queue/add-files: queue these files (the rip results page sends its output here).
   * No time limit, as when the page called it directly: a long list is checked file by file.
   */
  async addFiles(filePaths: string[]): Promise<IngressAddFilesResult> {
    const result = await this.request('/queue/add-files', { method: 'POST', body: { filePaths } }, 0);
    return result.data ?? {};
  }

  async processPending(maxItems: number = 25): Promise<number> {
    const result = await this.request('/queue/process-pending', {
      method: 'POST',
      body: { maxItems },
    });
    return result.data.processedCount;
  }

  async retryItem(itemId: string): Promise<IngressQueueItem> {
    const result = await this.request('/queue/retry', {
      method: 'POST',
      body: { itemId },
    });
    return result.data;
  }

  async markComplete(itemId: string): Promise<IngressQueueItem> {
    const result = await this.request('/queue/mark-complete', {
      method: 'POST',
      body: { itemId },
    });
    return result.data;
  }

  async updateClassification(itemId: string, classification: QueueClassificationOverride): Promise<IngressQueueItem> {
    const result = await this.request('/queue/update-classification', {
      method: 'POST',
      body: { itemId, classification },
    });
    return result.data;
  }

  /** Set a file aside (status `dismissed`). Retry, or Put back on the Activity page, brings it back. */
  async dismissItem(itemId: string): Promise<IngressQueueItem> {
    const result = await this.request('/queue/dismiss', {
      method: 'POST',
      body: { itemId },
    });
    return result.data;
  }

  /** Open rows whose file is no longer in the ingest folder. */
  async getMissingFiles(limit = 200): Promise<MissingQueueFiles> {
    const result = await this.request(`/queue/missing?limit=${limit}`);
    return result.data;
  }

  /**
   * Check every open row against the disk now. `quick` skips closing the rows whose file is
   * already in the library, which needs a walk of the whole library.
   */
  async checkMissingFiles(quick = false): Promise<Record<string, number>> {
    const result = await this.request(
      `/queue/missing/check${quick ? '?closeMoved=false' : ''}`, { method: 'POST' }, 120000,
    );
    return result.data;
  }

  /** Close every open row whose file is gone. No file is touched. */
  async clearMissingFiles(): Promise<{ cleared: number }> {
    const result = await this.request('/queue/missing/clear', { method: 'POST' }, 120000);
    return result.data;
  }

  async markFailed(itemId: string, reason: string): Promise<IngressQueueItem> {
    const result = await this.request('/queue/mark-failed', {
      method: 'POST',
      body: { itemId, reason },
    });
    return result.data;
  }

  async manualAssign(payload: QueueManualAssignPayload): Promise<IngressQueueItem> {
    const result = await this.request('/queue/manual-assign', {
      method: 'POST',
      body: payload,
    });
    return result.data;
  }

  async updateConfig(updates: Partial<IngressConfig>): Promise<IngressConfig> {
    const result = await this.request('/config', {
      method: 'PUT',
      body: updates,
    });
    return result.data;
  }

  /** file path -> status for the queue; with `filePaths`, only for those files. */
  async getQueueStatusMap(filePaths?: string[]): Promise<Record<string, QueueItemStatus>> {
    const params = new URLSearchParams();
    for (const path of filePaths ?? []) params.append('filePath', path);
    const query = params.toString();
    const result = await this.request(`/queue/status-map${query ? `?${query}` : ''}`);
    return result.data;
  }

  async getHealth(): Promise<Record<string, any>> {
    const result = await this.request('/health');
    return result.data;
  }

  async getHistory(limit: number = 50): Promise<Array<Record<string, any>>> {
    const result = await this.request(`/history?limit=${limit}`);
    return result.data.items;
  }
}

export default new IngressAutomationService();
