'use client';

import React from 'react';
import { Accordion, AccordionDetails, AccordionSummary, List, ListItem, ListItemText, Stack, Typography } from '@mui/material';
import { ExpandMore as ExpandIcon, HelpOutline as HelpIcon } from '@mui/icons-material';

export interface HelpItem {
  primary: string;
  secondary?: string;
}

export interface HelpPanelProps {
  title: string;
  items: HelpItem[];
  /** Collapsed unless asked otherwise. */
  defaultExpanded?: boolean;
  /** Space under the panel (theme spacing). */
  mb?: number;
}

/**
 * The in-app help panel: a quiet, collapsed accordion with a short list of steps. Used by the
 * Tape Capture page and by every workflow page's "How this works".
 */
export default function HelpPanel({ title, items, defaultExpanded = false, mb }: HelpPanelProps) {
  return (
    <Accordion
      disableGutters
      elevation={0}
      defaultExpanded={defaultExpanded}
      sx={{ border: 1, borderColor: 'divider', borderRadius: 1, '&:before': { display: 'none' }, mb }}
    >
      <AccordionSummary expandIcon={<ExpandIcon />}>
        <Stack direction="row" spacing={1} alignItems="center">
          <HelpIcon fontSize="small" color="action" />
          <Typography variant="body2" color="text.secondary">{title}</Typography>
        </Stack>
      </AccordionSummary>
      <AccordionDetails sx={{ pt: 0 }}>
        <List dense disablePadding>
          {items.map((item) => (
            <ListItem key={item.primary} disableGutters sx={{ alignItems: 'flex-start', py: 0.5 }}>
              <ListItemText
                primary={item.primary}
                secondary={item.secondary}
                primaryTypographyProps={{ variant: 'body2', fontWeight: 500 }}
                secondaryTypographyProps={{ variant: 'caption' }}
              />
            </ListItem>
          ))}
        </List>
      </AccordionDetails>
    </Accordion>
  );
}
