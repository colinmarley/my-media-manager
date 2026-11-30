import { accent } from '@/theme/tokens';

/**
 * How the row the keyboard shortcuts act on looks: an accent bar on its left edge and a tint,
 * distinct from a checked (selected) row.
 */
export function focusedRowSx(focused: boolean) {
  return focused
    ? {
      bgcolor: accent.tint,
      '& > td:first-of-type, & > th:first-of-type': { boxShadow: `inset 3px 0 0 ${accent.main}` },
      scrollMarginBlock: '64px',
    }
    : {};
}

/** The same look for a list row shown as a card (phone width): the accent bar on the card's left edge. */
export function focusedCardSx(focused: boolean) {
  return focused
    ? { bgcolor: accent.tint, boxShadow: `inset 3px 0 0 ${accent.main}`, scrollMarginBlock: '64px' }
    : {};
}
