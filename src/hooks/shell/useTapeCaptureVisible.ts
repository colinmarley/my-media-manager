'use client';

import { useEffect, useState } from 'react';
import TapeIngestService from '@/service/tape-ingest/TapeIngestService';

/** The sidebar entry this hook decides on (navConfig). */
export const TAPE_NAV_ID = 'tape-capture';

type Known = 'shown' | 'hidden';

// One answer per page load, shared by every mount of the shell.
let cached: Promise<Known> | null = null;
const listeners = new Set<(value: Known) => void>();

function load(): Promise<Known> {
  if (!cached) {
    cached = TapeIngestService.getAvailability()
      .then((availability): Known => (availability?.inUse === false ? 'hidden' : 'shown'))
      // A server without the check (or one that fails) keeps the entry, as before.
      .catch((): Known => 'shown');
  }
  return cached;
}

/** Ask the server again (after the tape settings are saved), and update the sidebar. */
export async function refreshTapeCaptureVisible(): Promise<void> {
  cached = null;
  const value = await load();
  listeners.forEach((listener) => listener(value));
}

/** Test helper: forget the answer. */
export function resetTapeCaptureVisible(): void {
  cached = null;
  listeners.clear();
}

/**
 * Whether the sidebar shows "Capture a tape": only once tape capture is set up (a tape ingest
 * folder in Settings) or in use (a tape or a tape session exists). Always on the tape page
 * itself, which keeps working by URL either way. Hidden while the answer is loading.
 */
export default function useTapeCaptureVisible(pathname: string | null): boolean {
  const [known, setKnown] = useState<Known | null>(null);
  useEffect(() => {
    let active = true;
    const listener = (value: Known) => { if (active) setKnown(value); };
    listeners.add(listener);
    void load().then(listener);
    return () => {
      active = false;
      listeners.delete(listener);
    };
  }, []);
  const onTapePage = pathname === '/tape' || Boolean(pathname?.startsWith('/tape/'));
  return onTapePage || known === 'shown';
}
