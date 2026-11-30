'use client';

import React, { useRef } from 'react';
import { Box, Button, Popover, Typography } from '@mui/material';
import { KeyboardOutlined } from '@mui/icons-material';
import { borders, fontFamilies, text } from '@/theme/tokens';
import { HELP_SHORTCUT, MOVE_SHORTCUTS, type ShortcutHelpEntry } from '@/hooks/shell/useListShortcuts';

interface Props {
  /** The page's own actions; the move keys and "?" are added around them. */
  actions: ShortcutHelpEntry[];
  open: boolean;
  onOpen: () => void;
  onClose: () => void;
  /** One line under the list, e.g. what a key does not do. */
  note?: string;
}

const KEY_NAMES: Record<string, string> = { Enter: 'Enter', ' ': 'Space', ArrowDown: '↓', ArrowUp: '↑' };

export const Key = ({ children }: { children: React.ReactNode }) => (
  <Box
    component="kbd"
    sx={{
      display: 'inline-block', minWidth: 22, px: 0.75, textAlign: 'center', fontFamily: fontFamilies.mono,
      fontSize: '0.75rem', lineHeight: '20px', border: `1px solid ${borders.strong}`, borderRadius: 0.75,
      color: text.primary,
    }}
  >
    {children}
  </Box>
);

/** A "Keyboard shortcuts" button and the popover it opens (also opened with `?`). */
const KeyboardShortcutsHelp: React.FC<Props> = ({ actions, open, onOpen, onClose, note }) => {
  const anchorRef = useRef<HTMLButtonElement>(null);
  const entries = [...MOVE_SHORTCUTS, ...actions, HELP_SHORTCUT];

  return (
    <>
      <Button
        ref={anchorRef}
        size="small"
        variant="text"
        startIcon={<KeyboardOutlined fontSize="small" />}
        onClick={onOpen}
        aria-haspopup="dialog"
        aria-expanded={open}
        sx={{ color: 'text.secondary' }}
      >
        Keyboard shortcuts
      </Button>
      <Popover
        open={open}
        anchorEl={anchorRef.current}
        onClose={onClose}
        anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }}
        transformOrigin={{ vertical: 'top', horizontal: 'right' }}
        slotProps={{ paper: { role: 'dialog', 'aria-label': 'Keyboard shortcuts', sx: { p: 2, maxWidth: 340 } } as React.HTMLAttributes<HTMLDivElement> }}
      >
        <Typography variant="h6" component="h2" sx={{ mb: 1 }}>Keyboard shortcuts</Typography>
        <Box component="dl" sx={{ m: 0, display: 'grid', gridTemplateColumns: 'auto 1fr', columnGap: 2, rowGap: 0.75, alignItems: 'center' }}>
          {entries.map((entry) => (
            <React.Fragment key={entry.label}>
              <Box component="dt" sx={{ display: 'flex', gap: 0.5 }}>
                {entry.keys.map((key) => <Key key={key}>{KEY_NAMES[key] ?? key}</Key>)}
              </Box>
              <Typography component="dd" variant="body2" sx={{ m: 0 }}>{entry.label}</Typography>
            </React.Fragment>
          ))}
        </Box>
        <Typography variant="caption" color="text.secondary" component="p" sx={{ mt: 1.5 }}>
          Shortcuts pause while you type in a field or a dialog is open.{note ? ` ${note}` : ''}
        </Typography>
      </Popover>
    </>
  );
};

export default KeyboardShortcutsHelp;
