/**
 * Loans on discs and tapes. A loan is a row of the backend's `loans` table; a
 * disc or tape record carries its open loan as `loanedTo` / `loanedAt` (both
 * null when it is home). The edit dialogs send those two plus `returnedAt`
 * back, and the backend turns them into table rows (backend/services/loans.py).
 */

export interface LoanFields {
  lentTo: string;
  since: string;      // YYYY-MM-DD, '' when unset
  returnedOn: string; // YYYY-MM-DD, '' when unset
}

export interface CurrentLoan {
  lentTo: string;
  since?: string;
}

/** What a dialog save sends; empty fields go as null. */
export interface LoanPayload {
  loanedTo: string | null;
  loanedAt: string | null;
  returnedAt: string | null;
}

type LoanRecord = { loanedTo?: unknown; loanedAt?: unknown };

const text = (value: unknown): string => (typeof value === 'string' ? value.trim() : '');
/** The date part of a stored date or timestamp. */
const day = (value: unknown): string => text(value).slice(0, 10);

/** Today as YYYY-MM-DD in local time — what a date input compares against. */
export function todayIso(): string {
  const now = new Date();
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

/** An error message for the dialog, or null when the loan fields are valid. */
export function validateLoan({ lentTo, since, returnedOn }: LoanFields, today: string = todayIso()): string | null {
  if ((since || returnedOn) && !lentTo.trim()) return 'Enter who it is lent to.';
  if (since && since > today) return '"Since" can\'t be in the future.';
  if (returnedOn && returnedOn > today) return '"Returned on" can\'t be in the future.';
  if (since && returnedOn && returnedOn < since) return '"Returned on" can\'t be before "since".';
  return null;
}

/**
 * The fields to send on save. A name with no return date lends it (or keeps
 * the loan), a return date closes the loan on that day, and clearing the name
 * closes it today.
 */
export function loanPayload({ lentTo, since, returnedOn }: LoanFields): LoanPayload {
  return { loanedTo: lentTo.trim() || null, loanedAt: since || null, returnedAt: returnedOn || null };
}

/** Prefill for the dialog: the open loan, if there is one. */
export function loanFields(item?: object | null): LoanFields {
  const record = (item ?? {}) as LoanRecord;
  const lentTo = text(record.loanedTo);
  return { lentTo, since: lentTo ? day(record.loanedAt) : '', returnedOn: '' };
}

/** The loan a record is under right now, or null when it is home. */
export function currentLoan(item: object): CurrentLoan | null {
  const record = item as LoanRecord;
  const lentTo = text(record.loanedTo);
  if (!lentTo) return null;
  return { lentTo, since: day(record.loanedAt) || undefined };
}

/** Items lent out and not yet returned. */
export function filterCurrentlyLent<T extends object>(items: T[]): T[] {
  return items.filter((item) => currentLoan(item) !== null);
}
