'use client';

import React, { useEffect, useState } from 'react';
import { List, ListItem, ListItemText, Paper, Typography } from '@mui/material';

import { listItemLoans, Loan, LoanKind, loanPeriod } from '@/service/catalog/LoanService';

/**
 * Everyone this disc or tape has been lent to. Shows nothing until there is
 * at least one loan, so an item that never left the shelf has no empty box.
 * `version` changes when the page saved something, to load the list again.
 */
export default function LoanHistory({ kind, id, version }: { kind: LoanKind; id: string; version: number }) {
  const [loans, setLoans] = useState<Loan[]>([]);

  useEffect(() => {
    let cancelled = false;
    listItemLoans(kind, id)
      .then((rows) => { if (!cancelled) setLoans(rows); })
      .catch(() => { if (!cancelled) setLoans([]); });
    return () => { cancelled = true; };
  }, [kind, id, version]);

  if (loans.length === 0) return null;

  return (
    <Paper variant="outlined" sx={{ p: 2, mb: 3 }}>
      <Typography variant="subtitle2" component="h2">Loans ({loans.length})</Typography>
      <List dense disablePadding aria-label="Loans">
        {loans.map((loan) => (
          <ListItem key={loan.id} disableGutters>
            <ListItemText
              primary={loan.borrower}
              secondary={loan.returnedOn ? loanPeriod(loan) : `Out ${loanPeriod(loan)}`}
            />
          </ListItem>
        ))}
      </List>
    </Paper>
  );
}
