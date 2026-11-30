/**
 * Settings > Status and Export. Routes: backend api/system_status.py and api/export.py.
 */
import { api } from '../api/apiClient';

export type ConnectionState = 'ok' | 'unreachable' | 'not_configured';

export interface ConnectionCheck {
  id: string;
  label: string;
  status: ConnectionState;
  detail: string | null;
  error: string | null;
  checkedAt: string;
  lastOkAt: string | null;
  lastError: string | null;
  lastErrorAt: string | null;
}

export interface ConnectionsReport {
  checkedAt: string;
  connections: ConnectionCheck[];
}

export interface BackgroundJob {
  id: string;
  label: string;
  description: string;
  enabled: boolean;
  note: string | null;
  running: boolean;
  lastStartedAt: string | null;
  lastFinishedAt: string | null;
  result: 'ok' | 'failed' | 'stopped' | null;
  summary: string | null;
  lastError: string | null;
  lastErrorAt: string | null;
}

/** The checks wait up to 8 s each, all at once; allow a little more. */
const CONNECTIONS_TIMEOUT_MS = 20_000;

export function getConnections(): Promise<ConnectionsReport> {
  return api.post<ConnectionsReport>('/api/system/connections', {}, CONNECTIONS_TIMEOUT_MS);
}

export async function getBackgroundJobs(): Promise<BackgroundJob[]> {
  return (await api.get<{ jobs: BackgroundJob[] }>('/api/system/jobs')).jobs;
}

/** The Home checklist's server-side steps (GET /api/system/setup). Booleans only. */
export interface SetupState {
  /** The ingest folder is set and exists. */
  ingestFolder: boolean;
  /** The library folder is set and exists. */
  libraryFolder: boolean;
  /** An OMDb or TMDB key is set on the server. */
  metadataKey: boolean;
  /** A disc ripper address is set on the server. */
  ripperConfigured: boolean;
  /** The finished checklist was put away for good. */
  checklistDismissed: boolean;
}

export function getSetupState(): Promise<SetupState> {
  return api.get<SetupState>('/api/system/setup');
}

export async function setChecklistDismissed(dismissed: boolean): Promise<void> {
  await api.put<{ checklistDismissed: boolean }>('/api/system/setup/checklist', { dismissed });
}

/** Same-origin links (through the backend proxy, with the session cookie) for the CSV downloads. */
export const EXPORT_LINKS = {
  titles: '/api/backend/api/export/titles.csv',
  media: '/api/backend/api/export/media.csv',
} as const;

/** Where the Rip page and other screens point when something outside the app is down. */
export const CONNECTIONS_PANEL_HREF = '/settings?tab=status';

/** "3 Dec 2026, 14:05", or "—" for no date. */
export function statusTime(value: string | null | undefined): string {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '—';
  return date.toLocaleString(undefined, { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' });
}
