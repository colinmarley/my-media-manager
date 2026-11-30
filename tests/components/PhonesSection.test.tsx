import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const get = vi.fn();
const del = vi.fn();
vi.mock('@/service/api/apiClient', async () => {
  const actual = await vi.importActual<typeof import('../../src/service/api/apiClient')>(
    '../../src/service/api/apiClient',
  );
  return {
    ...actual,
    api: { ...actual.api, get: (...args: unknown[]) => get(...args), delete: (...args: unknown[]) => del(...args) },
  };
});

import PhonesSection, { phoneDate, type SignedInPhone } from '../../src/app/settings/_components/PhonesSection';
import { ApiError } from '../../src/service/api/apiClient';

const PIXEL: SignedInPhone = {
  id: 'p1', deviceName: 'Pixel', createdAt: '2026-06-01T10:00:00+00:00',
  lastUsedAt: '2026-11-28T10:00:00+00:00', expiresAt: '2026-11-28T10:00:00+00:00',
};
const UNNAMED: SignedInPhone = {
  id: 'p2', deviceName: null, createdAt: '2026-09-01T10:00:00+00:00', lastUsedAt: null,
  expiresAt: '2027-03-01T10:00:00+00:00',
};

describe('phoneDate', () => {
  it('shows a dash when there is no date', () => {
    expect(phoneDate(null)).toBe('—');
    expect(phoneDate('not a date')).toBe('—');
    expect(phoneDate('2026-06-01T10:00:00+00:00')).not.toBe('—');
  });
});

describe('PhonesSection', () => {
  beforeEach(() => {
    get.mockReset();
    del.mockReset();
  });

  it('lists the phones signed in', async () => {
    get.mockResolvedValue([PIXEL, UNNAMED]);
    render(<PhonesSection />);
    const table = await screen.findByRole('table', { name: 'Phones signed in' });
    const rows = within(table).getAllByRole('row');
    expect(rows).toHaveLength(3);
    expect(within(rows[1]).getByText('Pixel')).toBeInTheDocument();
    expect(within(rows[2]).getByText('Unnamed phone')).toBeInTheDocument();
    expect(within(rows[2]).getByText('—')).toBeInTheDocument();
    expect(get).toHaveBeenCalledWith('/auth/phones');
    expect(screen.getByRole('button', { name: 'Remove all phones' })).toBeInTheDocument();
  });

  it('says so when no phone is signed in', async () => {
    get.mockResolvedValue([]);
    render(<PhonesSection />);
    expect(await screen.findByText('No phones are signed in.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Remove all phones' })).not.toBeInTheDocument();
  });

  it('shows an error with a retry when the list cannot load', async () => {
    get.mockRejectedValueOnce(new ApiError(500, 'boom')).mockResolvedValueOnce([PIXEL]);
    render(<PhonesSection />);
    expect(await screen.findByText(/Could not load the phones/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('Pixel')).toBeInTheDocument();
  });

  it('removes one phone only after the confirm', async () => {
    get.mockResolvedValueOnce([PIXEL, UNNAMED]).mockResolvedValueOnce([UNNAMED]);
    del.mockResolvedValue({ removed: 1 });
    render(<PhonesSection />);
    fireEvent.click(await screen.findByRole('button', { name: 'Remove Pixel' }));

    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/asked for the passphrase/)).toBeInTheDocument();
    expect(del).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Remove' }));

    await waitFor(() => expect(del).toHaveBeenCalledWith('/auth/phones/p1'));
    expect(await screen.findByText('Pixel is signed out.')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Remove Pixel' })).not.toBeInTheDocument());
  });

  it('does nothing when the confirm is cancelled', async () => {
    get.mockResolvedValue([PIXEL]);
    render(<PhonesSection />);
    fireEvent.click(await screen.findByRole('button', { name: 'Remove Pixel' }));
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(del).not.toHaveBeenCalled();
  });

  it('removes every phone after the confirm', async () => {
    get.mockResolvedValueOnce([PIXEL, UNNAMED]).mockResolvedValueOnce([]);
    del.mockResolvedValue({ removed: 2 });
    render(<PhonesSection />);
    fireEvent.click(await screen.findByRole('button', { name: 'Remove all phones' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/This browser stays signed in/)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Remove all phones' }));

    await waitFor(() => expect(del).toHaveBeenCalledWith('/auth/phones'));
    expect(await screen.findByText('Every phone is signed out.')).toBeInTheDocument();
    expect(await screen.findByText('No phones are signed in.')).toBeInTheDocument();
  });

  it('explains a phone that was already gone and refreshes the list', async () => {
    get.mockResolvedValueOnce([PIXEL]).mockResolvedValueOnce([]);
    del.mockRejectedValue(new ApiError(404, '{"detail":"gone"}'));
    render(<PhonesSection />);
    fireEvent.click(await screen.findByRole('button', { name: 'Remove Pixel' }));
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Remove' }));
    expect(await screen.findByText(/already signed out/)).toBeInTheDocument();
    expect(await screen.findByText('No phones are signed in.')).toBeInTheDocument();
  });
});
