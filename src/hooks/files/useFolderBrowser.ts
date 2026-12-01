'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { listFolderRoots, listSubfolders, type FolderEntry } from '@/service/files/FolderBrowseService';
import { parentPath } from '@/utils/folderPath';

/**
 * The browsing core of the folder picker: where it is ('' is the drive roots), the subfolders
 * there, and whether they are loading or failed. Only the newest listing is kept.
 */
export default function useFolderBrowser({ active, initialPath = '' }: { active: boolean; initialPath?: string }) {
  const [path, setPath] = useState(initialPath);
  const [entries, setEntries] = useState<FolderEntry[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reloads, setReloads] = useState(0);
  const requestId = useRef(0);

  // Each time the picker opens it starts at the given folder.
  useEffect(() => {
    if (active) setPath(initialPath);
  }, [active, initialPath]);

  useEffect(() => {
    if (!active) return;
    const id = ++requestId.current;
    setLoading(true);
    setError(null);
    (path ? listSubfolders(path) : listFolderRoots())
      .then((found) => {
        if (id === requestId.current) setEntries(found);
      })
      .catch((err: unknown) => {
        if (id !== requestId.current) return;
        setEntries([]);
        setError(err instanceof Error ? err.message : 'Failed to load the folder');
      })
      .finally(() => {
        if (id === requestId.current) setLoading(false);
      });
  }, [active, path, reloads]);

  const navigate = useCallback((next: string) => setPath(next.trim()), []);
  const goUp = useCallback(() => setPath((current) => parentPath(current)), []);
  const reload = useCallback(() => setReloads((n) => n + 1), []);

  return { path, entries, loading, error, navigate, goUp, reload, atRoots: path === '' };
}
