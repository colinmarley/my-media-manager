import { useEffect, useState } from 'react';

import { api } from '@/service/api/apiClient';

interface Params {
  folderPath: string | null;
  nfoMetadata: Record<string, unknown> | null;
}

/**
 * Read NFO from disk when the catalog record has no NFO metadata but a folderPath is known.
 */
const useNfoFromDisk = ({ folderPath, nfoMetadata }: Params) => {
  const [diskNfoData, setDiskNfoData] = useState<Record<string, unknown> | null>(null);

  useEffect(() => {
    if (!folderPath || nfoMetadata) {
      setDiskNfoData(null);
      return;
    }
    api
      .post<{ data?: Record<string, unknown> | null }>('/api/files/dest-folder/nfo', { folderPath }, { timeoutMs: 0 })
      .then((data) => setDiskNfoData(data?.data ?? null))
      .catch(() => setDiskNfoData(null));
  }, [folderPath, nfoMetadata]);

  return diskNfoData;
};

export default useNfoFromDisk;
