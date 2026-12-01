import { api } from '@/service/api/apiClient';
import {
  ComplianceApplyResult,
  ComplianceFinding,
  CompliancePreview,
  ComplianceScanStatus,
  ComplianceStatus,
  ComplianceSummary,
} from '../../types/library/LibraryCompliance';

interface ApiResponse<T> {
  success: boolean;
  data: T;
}

class LibraryComplianceService {
  private readonly baseUrl: string;

  constructor() {
    this.baseUrl = '/api/library/compliance';
  }

  private async request<T>(path: string, init?: { method?: 'POST' | 'PATCH'; body?: unknown }): Promise<T> {
    const { data: payload } = await api.request<ApiResponse<T>>(`${this.baseUrl}${path}`, {
      method: init?.method,
      json: init?.body,
      // No time limit, as before: applying a finding moves files.
      timeoutMs: 0,
      errorMessage: (status, body) => body || `Compliance request failed (${status})`,
    });
    return payload.data;
  }

  /** Checks the library folder of one media type (the server knows where it is). */
  async startScan(mediaType: string): Promise<{ scanId: string }> {
    return this.request<{ scanId: string; libraryPath: string; status: string }>('/scan', {
      method: 'POST',
      body: { mediaType },
    });
  }

  async getScanStatus(scanId: string): Promise<ComplianceScanStatus> {
    return this.request<ComplianceScanStatus>(`/scan/status/${encodeURIComponent(scanId)}`);
  }

  async cancelScan(scanId: string): Promise<void> {
    await this.request<{ scanId: string; status: string }>(`/scan/${encodeURIComponent(scanId)}/cancel`, {
      method: 'POST',
    });
  }

  async getFindings(filters?: {
    status?: ComplianceStatus;
    severity?: string;
    issueType?: string;
    scanId?: string;
    limit?: number;
    offset?: number;
  }): Promise<ComplianceFinding[]> {
    const query = new URLSearchParams();
    if (filters?.status) query.set('status', filters.status);
    if (filters?.severity) query.set('severity', filters.severity);
    if (filters?.issueType) query.set('issueType', filters.issueType);
    if (filters?.scanId) query.set('scanId', filters.scanId);
    if (typeof filters?.limit === 'number') query.set('limit', String(filters.limit));
    if (typeof filters?.offset === 'number') query.set('offset', String(filters.offset));

    const data = await this.request<{ findings: ComplianceFinding[] }>(
      `/findings${query.toString() ? `?${query.toString()}` : ''}`,
    );
    return data.findings || [];
  }

  async getFinding(findingId: string): Promise<ComplianceFinding> {
    const data = await this.request<{ finding: ComplianceFinding }>(
      `/findings/${encodeURIComponent(findingId)}`,
    );
    return data.finding;
  }

  async updateFindingStatus(findingId: string, status: ComplianceStatus): Promise<ComplianceFinding> {
    const data = await this.request<{ finding: ComplianceFinding }>(
      `/findings/${encodeURIComponent(findingId)}`,
      {
        method: 'PATCH',
        body: { status },
      },
    );
    return data.finding;
  }

  async updateAction(
    findingId: string,
    actionId: string,
    updates: { selected?: boolean; targetPath?: string | null },
  ): Promise<void> {
    await this.request<{ action: unknown }>(
      `/findings/${encodeURIComponent(findingId)}/actions/${encodeURIComponent(actionId)}`,
      {
        method: 'PATCH',
        body: {
          selected: updates.selected,
          targetPath: updates.targetPath,
        },
      },
    );
  }

  async previewFinding(findingId: string, actionIds?: string[]): Promise<CompliancePreview> {
    return this.request<CompliancePreview>(`/findings/${encodeURIComponent(findingId)}/preview`, {
      method: 'POST',
      body: { actionIds },
    });
  }

  async applyFinding(findingId: string, actionIds?: string[]): Promise<ComplianceApplyResult> {
    return this.request<ComplianceApplyResult>(`/findings/${encodeURIComponent(findingId)}/apply`, {
      method: 'POST',
      body: { actionIds },
    });
  }

  async bulkStatus(findingIds: string[], status: ComplianceStatus): Promise<void> {
    await this.request<{ requested: number; updated: number; status: string }>('/bulk/status', {
      method: 'POST',
      body: { findingIds, status },
    });
  }

  async bulkApply(findingIds: string[]): Promise<{ total: number; successful: number; failed: number }> {
    return this.request<{ total: number; successful: number; failed: number }>('/bulk/apply', {
      method: 'POST',
      body: { findingIds },
    });
  }

  async getSummary(): Promise<ComplianceSummary> {
    return this.request<ComplianceSummary>('/summary');
  }
}

export default new LibraryComplianceService();
