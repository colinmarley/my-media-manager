/**
 * Browsing the backend's file system for a folder: the drive roots (GET /api/files/roots) and a
 * folder's subfolders (POST /api/files/browse). No time limit, as before: a network share can
 * be slow to list.
 */
import { api } from '@/service/api/apiClient';

export interface FolderEntry {
  name: string;
  path: string;
}

interface BrowseEntry extends FolderEntry {
  isDirectory: boolean;
  size?: number;
}

export async function listFolderRoots(): Promise<FolderEntry[]> {
  const result = await api.get<{ data?: BrowseEntry[] }>('/api/files/roots', {
    timeoutMs: 0,
    errorMessage: 'Failed to load drive roots',
  });
  return (result?.data ?? []).map(({ name, path }) => ({ name, path }));
}

/** The subfolders of `path` (files are left out). */
export async function listSubfolders(path: string): Promise<FolderEntry[]> {
  const result = await api.post<{ data?: BrowseEntry[] }>('/api/files/browse', { path }, {
    timeoutMs: 0,
    errorMessage: 'Failed to load directory',
  });
  return (result?.data ?? []).filter((entry) => entry.isDirectory).map(({ name, path: p }) => ({ name, path: p }));
}
