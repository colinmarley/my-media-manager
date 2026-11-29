'use client';

import React, { useState } from 'react';
import { Button, Chip, Stack } from '@mui/material';

import { useNotify } from '@/context/NotificationContext';
import { LoanKind, markReturned } from '@/service/catalog/LoanService';
import { currentLoan } from '@/utils/loanUtils';

/**
 * "Lent to Sam since 2026-11-03" with a button that marks it returned today.
 * Renders nothing for an item that is home.
 */
export default function LoanChip({
  item, kind, onReturned,
}: {
  item: { id: string; title: string };
  kind: LoanKind;
  onReturned: () => void;
}) {
  const notify = useNotify();
  const [busy, setBusy] = useState(false);
  const loan = currentLoan(item);
  if (!loan) return null;

  const giveBack = async () => {
    setBusy(true);
    try {
      await markReturned(kind, item.id);
      notify(`"${item.title}" is back from ${loan.lentTo}.`, 'success');
      onReturned();
    } catch (e) {
      notify(e instanceof Error ? e.message : 'Could not mark it returned.', 'error');
    } finally {
      setBusy(false);
    }
  };

  return (
    <Stack direction="row" spacing={0.5} alignItems="center">
      <Chip
        label={`Lent to ${loan.lentTo}${loan.since ? ` since ${loan.since}` : ''}`}
        size="small" color="secondary" variant="outlined"
      />
      <Button
        size="small" onClick={giveBack} disabled={busy} sx={{ whiteSpace: 'nowrap' }}
        aria-label={`Mark ${item.title} returned`}
      >
        Mark returned
      </Button>
    </Stack>
  );
}
