import { useCallback, useEffect, useRef, useState } from 'react';

import { useNotify } from '@/context/NotificationContext';
import LibraryComplianceService from '@/service/library/LibraryComplianceService';

/** The library folders a name check covers, in the order they are checked. */
export const NAME_CHECK_FOLDERS = [
  { mediaType: 'movie', label: 'Movies' },
  { mediaType: 'series', label: 'Shows' },
  { mediaType: 'documentary', label: 'Documentaries' },
  { mediaType: 'live_performance', label: 'Live performances' },
] as const;

interface Params {
  /** Called once every folder has been checked, to reload the list. */
  onFinished: () => Promise<unknown> | void;
  pollMs?: number;
}

const wait = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

/**
 * "Check names": checks every library folder against the naming rules, one folder after the
 * other (the backend runs one scan per folder), and reports what it found. The folders come
 * from the server's settings, so nothing is typed here.
 */
const useNameCheck = ({ onFinished, pollMs = 1500 }: Params) => {
  const notify = useNotify();
  const [checking, setChecking] = useState(false);
  /** "Shows: 12 of 88 folders", while a check runs. */
  const [progress, setProgress] = useState<string | null>(null);
  const mountedRef = useRef(true);
  const onFinishedRef = useRef(onFinished);
  onFinishedRef.current = onFinished;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const start = useCallback(async () => {
    if (checking) return;
    setChecking(true);
    let found = 0;
    const failed: string[] = [];
    try {
      for (const folder of NAME_CHECK_FOLDERS) {
        if (!mountedRef.current) return;
        setProgress(`${folder.label}: starting`);
        try {
          const { scanId } = await LibraryComplianceService.startScan(folder.mediaType);
          for (;;) {
            const status = await LibraryComplianceService.getScanStatus(scanId);
            if (!mountedRef.current) return;
            setProgress(`${folder.label}: ${status.processedFolders.toLocaleString()} of ${status.totalFolders.toLocaleString()} folders`);
            if (status.status !== 'running') {
              if (status.status === 'completed') found += status.findingsCount;
              else failed.push(folder.label);
              break;
            }
            await wait(pollMs);
          }
        } catch {
          failed.push(folder.label);
        }
      }
      if (!mountedRef.current) return;
      if (failed.length > 0) {
        notify(`Could not check ${failed.join(', ')}. The other folders were checked.`, 'error');
      } else {
        notify(found ? `Name check finished: ${found.toLocaleString()} thing${found === 1 ? '' : 's'} found.` : 'Name check finished: nothing found.', 'success');
      }
      await onFinishedRef.current();
    } finally {
      if (mountedRef.current) {
        setChecking(false);
        setProgress(null);
      }
    }
  }, [checking, notify, pollMs]);

  return { checking, progress, start };
};

export default useNameCheck;
