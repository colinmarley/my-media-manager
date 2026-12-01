import { DISC_RIPPER_PROXY_BASE, discRipperApi as api } from '@/service/api/apiClient';
import { ApiError } from '@/service/api/apiErrors';
import { formatBytes as formatBytesShared } from '@/utils/format';
import type {
  DiscInfoResponse,
  ExtrasTypeOption,
  JobAnalysis,
  NamingPreview,
  RipJob,
  RipTitleRecord,
  StartJobRequest,
} from '@/types/disc-ripper/DiscRipper.type';

export type {
  DiscTitle,
  DiscInfoResponse,
  RipJob,
  JobAnalysis,
  StartJobRequest,
} from '@/types/disc-ripper/DiscRipper.type';

// Same-origin proxy (src/app/api/disc-ripper): it holds the ripper's address
// (DISC_RIPPER_URL) and sits behind the session check in middleware.ts.
export { DISC_RIPPER_PROXY_BASE };

function formatDuration(seconds: number): string {
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  return h > 0
    ? `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
    : `${m}:${String(s).padStart(2, '0')}`;
}

function formatBytes(bytes: number): string {
  return formatBytesShared(bytes, { precision: 'video' });
}

export const DiscRipperService = {
  /**
   * Scan the disc in the drive. `minLengthSeconds` asks for titles down to
   * that length (0 for every title) instead of MakeMKV's own minimum, which
   * leaves out short titles. A ripper build that does not know the parameter
   * ignores it and scans as usual: its answer then has no
   * `disc.min_length_seconds`.
   */
  async getDiscInfo(options?: { minLengthSeconds?: number }): Promise<DiscInfoResponse> {
    const query = options?.minLengthSeconds != null ? { min_length: options.minLengthSeconds } : undefined;
    return api.get<DiscInfoResponse>('/disc/info', { query });
  },

  async startJob(req: StartJobRequest): Promise<RipJob> {
    return api.post<RipJob>('/jobs/start', req);
  },

  /**
   * The folder and file names the ripper would deliver a job started with
   * `req` under, from its own naming code. Null from a ripper build without
   * the endpoint (404); any other failure, and a cancel through `signal`, throws.
   */
  async previewNames(req: StartJobRequest, signal?: AbortSignal): Promise<NamingPreview | null> {
    try {
      return await api.post<NamingPreview>('/naming/preview', req, { signal });
    } catch (e: unknown) {
      if (e instanceof ApiError && e.status === 404) return null;
      throw e;
    }
  },

  /** The extras categories the ripper names files for; null when it cannot say. */
  async getExtrasTypes(): Promise<ExtrasTypeOption[] | null> {
    try {
      const data = await api.get<ExtrasTypeOption[]>('/naming/extras-types');
      return Array.isArray(data) && data.length ? data : null;
    } catch {
      return null;
    }
  },

  async stopJob(jobId: string): Promise<void> {
    await api.post(`/jobs/${jobId}/stop`);
  },

  async listJobs(status?: string): Promise<RipJob[]> {
    return api.get<RipJob[]>('/jobs', { query: status ? { status } : undefined });
  },

  async getJob(jobId: string): Promise<RipJob> {
    return api.get<RipJob>(`/jobs/${jobId}`);
  },

  streamUrl(jobId: string, fileIndex: number): string {
    return `${DISC_RIPPER_PROXY_BASE}/jobs/${jobId}/files/${fileIndex}/stream`;
  },

  /** Server-Sent Events stream of a job's log lines (ends with a `[EOF]` message). */
  logStreamUrl(jobId: string): string {
    return `${DISC_RIPPER_PROXY_BASE}/jobs/${jobId}/log`;
  },

  async getFileDuration(jobId: string, fileIndex: number): Promise<number | null> {
    try {
      const data = await api.get<{ duration?: number }>(`/jobs/${jobId}/files/${fileIndex}/metadata`);
      return data?.duration ?? null;
    } catch {
      return null;
    }
  },

  /** Per-file records of a job; empty on a ripper build that does not keep them. */
  async getJobTitles(jobId: string): Promise<RipTitleRecord[]> {
    try {
      const data = await api.get<RipTitleRecord[]>(`/jobs/${jobId}/titles`);
      return Array.isArray(data) ? data : [];
    } catch {
      return [];
    }
  },

  async retryJob(jobId: string): Promise<RipJob> {
    return api.post<RipJob>(`/jobs/${jobId}/retry`);
  },

  async renameFile(jobId: string, fileIndex: number, newName: string): Promise<RipJob> {
    return api.patch<RipJob>(`/jobs/${jobId}/files/${fileIndex}`, { name: newName });
  },

  async analyzeJob(jobId: string): Promise<JobAnalysis> {
    return api.post<JobAnalysis>(`/jobs/${jobId}/analyze`, {}, { timeoutMs: 130_000 });
  },

  async getJobAnalysis(jobId: string): Promise<JobAnalysis | null> {
    try {
      return await api.get<JobAnalysis>(`/jobs/${jobId}/analysis`);
    } catch (e: unknown) {
      if (e instanceof ApiError && e.status === 404) return null;
      throw e;
    }
  },

  formatDuration,
  formatBytes,
};
