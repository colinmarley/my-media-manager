'use client';

import { useEffect } from 'react';
import useShellStore from '@/store/useShellStore';

/**
 * Names the record a detail page shows, so the top bar reads "Titles / Alien" instead of
 * repeating the sidebar entry. Cleared when the page goes away.
 */
export default function useShellPageName(name: string | null | undefined): void {
  const setPageName = useShellStore((state) => state.setPageName);
  useEffect(() => {
    setPageName(name || null);
    return () => setPageName(null);
  }, [name, setPageName]);
}
