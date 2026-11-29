import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn(), post: vi.fn(), delete: vi.fn() }));
vi.mock('@/service/api/apiClient', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/api/apiClient')>();
  return { ...actual, api };
});

import LoanChip from '@/app/discs/_components/LoanChip';
import LoanHistory from '@/app/discs/_components/LoanHistory';
import { NotificationProvider } from '@/context/NotificationContext';

const show = (ui: React.ReactElement) => render(<NotificationProvider>{ui}</NotificationProvider>);

describe('LoanChip', () => {
  beforeEach(() => Object.values(api).forEach((fn) => fn.mockReset()));

  it('shows nothing for an item that is home', () => {
    show(<LoanChip item={{ id: 'd1', title: 'Heat' }} kind="discs" onReturned={vi.fn()} />);
    expect(screen.queryByText(/Lent to/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('marks a lent disc returned and tells the list to reload', async () => {
    api.post.mockResolvedValue({});
    const onReturned = vi.fn();
    const item = { id: 'd1', title: 'Heat', loanedTo: 'Sam', loanedAt: '2026-11-03' };
    show(<LoanChip item={item} kind="discs" onReturned={onReturned} />);
    expect(screen.getByText('Lent to Sam since 2026-11-03')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Mark Heat returned' }));

    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/catalog/discs/d1/loans/return', {}));
    await waitFor(() => expect(onReturned).toHaveBeenCalledTimes(1));
    expect(await screen.findByText('"Heat" is back from Sam.')).toBeInTheDocument();
  });

  it('says why when it could not be marked returned', async () => {
    api.post.mockRejectedValue(new Error('It is not lent out.'));
    const onReturned = vi.fn();
    show(<LoanChip item={{ id: 't1', title: 'Home video', loanedTo: 'Ana' } as { id: string; title: string }} kind="tapes" onReturned={onReturned} />);

    fireEvent.click(screen.getByRole('button', { name: 'Mark Home video returned' }));

    expect(await screen.findByText('It is not lent out.')).toBeInTheDocument();
    expect(api.post).toHaveBeenCalledWith('/api/catalog/tapes/t1/loans/return', {});
    expect(onReturned).not.toHaveBeenCalled();
  });
});

describe('LoanHistory', () => {
  beforeEach(() => Object.values(api).forEach((fn) => fn.mockReset()));

  it('lists the open loan and the finished ones', async () => {
    api.get.mockResolvedValue([
      { id: 'l2', itemType: 'disc', itemId: 'd1', borrower: 'Bo', loanedOn: '2026-11-12', returnedOn: null },
      { id: 'l1', itemType: 'disc', itemId: 'd1', borrower: 'Sam', loanedOn: null, returnedOn: '2026-11-10' },
    ]);
    show(<LoanHistory kind="discs" id="d1" version={1} />);

    const list = await screen.findByRole('list', { name: 'Loans' });
    expect(api.get).toHaveBeenCalledWith('/api/catalog/discs/d1/loans');
    const rows = within(list).getAllByRole('listitem').map((row) => row.textContent);
    expect(rows).toEqual(['BoOut since 2026-11-12', 'Samdate not recorded to 2026-11-10']);
    expect(screen.getByRole('heading', { name: 'Loans (2)' })).toBeInTheDocument();
  });

  it('shows nothing for an item that was never lent', async () => {
    api.get.mockResolvedValue([]);
    const { container } = show(<LoanHistory kind="tapes" id="t1" version={1} />);
    await waitFor(() => expect(api.get).toHaveBeenCalled());
    expect(container.querySelector('ul')).toBeNull();
  });
});
