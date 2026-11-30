'use client';

import { useMediaQuery, useTheme } from '@mui/material';

/**
 * True under 600 px (MUI's `sm` breakpoint), where the wide lists (Discs & Tapes, the Inbox,
 * To-Do) show each row as a card. Desktop-first: false during SSR, so a wide screen never
 * flashes the cards.
 */
export default function usePhoneLayout(): boolean {
  const theme = useTheme();
  return useMediaQuery(theme.breakpoints.down('sm'));
}
