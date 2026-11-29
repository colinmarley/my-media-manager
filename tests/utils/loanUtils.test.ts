import { describe, expect, it } from 'vitest';

import { currentLoan, filterCurrentlyLent, loanFields, loanPayload, validateLoan } from '@/utils/loanUtils';

describe('currentLoan', () => {
  it('reads the open loan the record carries', () => {
    expect(currentLoan({ loanedTo: 'Sam', loanedAt: '2026-11-03' })).toEqual({ lentTo: 'Sam', since: '2026-11-03' });
    expect(currentLoan({ loanedTo: 'Sam', loanedAt: null })).toEqual({ lentTo: 'Sam', since: undefined });
  });

  it('keeps only the date of a timestamp', () => {
    expect(currentLoan({ loanedTo: 'Sam', loanedAt: '2026-11-03T18:45:10.000Z' })?.since).toBe('2026-11-03');
  });

  it('is null for an item that is home', () => {
    expect(currentLoan({})).toBeNull();
    expect(currentLoan({ loanedTo: null, loanedAt: null })).toBeNull();
    expect(currentLoan({ loanedTo: '   ' })).toBeNull();
  });

  it('does not guess at other spellings: the server is the one source', () => {
    expect(currentLoan({ loans: [{ loanedTo: 'Sam' }] })).toBeNull();
    expect(currentLoan({ onLoan: true, lentTo: 'Ana' })).toBeNull();
  });
});

describe('filterCurrentlyLent', () => {
  it('keeps the items that are out', () => {
    const items = [{ id: 'a', loanedTo: 'Sam' }, { id: 'b', loanedTo: null }, { id: 'c' }];
    expect(filterCurrentlyLent(items).map((item) => item.id)).toEqual(['a']);
  });
});

describe('loanFields', () => {
  it('prefills the dialog from the open loan', () => {
    expect(loanFields({ loanedTo: 'Sam', loanedAt: '2026-11-03' })).toEqual({ lentTo: 'Sam', since: '2026-11-03', returnedOn: '' });
  });

  it('is empty for a new item or one that is home', () => {
    const empty = { lentTo: '', since: '', returnedOn: '' };
    expect(loanFields(null)).toEqual(empty);
    expect(loanFields({ loanedTo: null, loanedAt: '2026-11-03' })).toEqual(empty);
  });
});

describe('loanPayload', () => {
  it('sends the three fields, empty ones as null', () => {
    expect(loanPayload({ lentTo: ' Sam ', since: '2026-11-03', returnedOn: '' }))
      .toEqual({ loanedTo: 'Sam', loanedAt: '2026-11-03', returnedAt: null });
    expect(loanPayload({ lentTo: '', since: '', returnedOn: '' }))
      .toEqual({ loanedTo: null, loanedAt: null, returnedAt: null });
    expect(loanPayload({ lentTo: 'Sam', since: '2026-11-03', returnedOn: '2026-11-10' }).returnedAt).toBe('2026-11-10');
  });
});

describe('validateLoan', () => {
  const today = '2026-11-29';

  it('accepts an empty loan and a complete one', () => {
    expect(validateLoan({ lentTo: '', since: '', returnedOn: '' }, today)).toBeNull();
    expect(validateLoan({ lentTo: 'Sam', since: '2026-11-03', returnedOn: '2026-11-10' }, today)).toBeNull();
  });

  it('needs a name when a date is given', () => {
    expect(validateLoan({ lentTo: ' ', since: '2026-11-03', returnedOn: '' }, today)).toBe('Enter who it is lent to.');
  });

  it('refuses dates in the future and a return before the start', () => {
    expect(validateLoan({ lentTo: 'Sam', since: '2026-12-01', returnedOn: '' }, today)).toMatch(/future/);
    expect(validateLoan({ lentTo: 'Sam', since: '', returnedOn: '2026-12-01' }, today)).toMatch(/future/);
    expect(validateLoan({ lentTo: 'Sam', since: '2026-11-10', returnedOn: '2026-11-03' }, today)).toMatch(/before/);
  });
});
