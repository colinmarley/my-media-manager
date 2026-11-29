import { api } from '@/service/api/apiClient';

export type LoanKind = 'discs' | 'tapes';

export interface Loan {
  id: string;
  itemType: 'disc' | 'tape';
  itemId: string;
  borrower: string;
  loanedOn: string | null;   // YYYY-MM-DD
  returnedOn: string | null; // YYYY-MM-DD, null while it is out
}

/** A disc's or tape's loans, the open one first, then the most recently returned. */
export function listItemLoans(kind: LoanKind, id: string): Promise<Loan[]> {
  return api.get<Loan[]>(`/api/catalog/${kind}/${encodeURIComponent(id)}/loans`);
}

/** Marks the open loan returned today. */
export function markReturned(kind: LoanKind, id: string): Promise<Loan> {
  return api.post<Loan>(`/api/catalog/${kind}/${encodeURIComponent(id)}/loans/return`, {});
}

/** "Sam, 3 Nov 2026 to 10 Nov 2026" style dates for the history list. */
export function loanPeriod(loan: Pick<Loan, 'loanedOn' | 'returnedOn'>): string {
  const from = loan.loanedOn ?? 'date not recorded';
  return loan.returnedOn ? `${from} to ${loan.returnedOn}` : `since ${from}`;
}
