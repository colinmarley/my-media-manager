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
