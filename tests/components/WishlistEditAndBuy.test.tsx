import React from 'react';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { vi, describe, it, expect, beforeEach } from 'vitest';

import WishlistPage from '../../src/app/wishlist/page';
import { NotificationProvider } from '../../src/context/NotificationContext';
import { wishlistDiscDraft, wishlistDiscFormat } from '../../src/service/catalog/WishlistService';

const listWishlistMock = vi.fn();
const updateWishlistItemMock = vi.fn();
const deleteWishlistItemMock = vi.fn();
const createDiscMock = vi.fn();

vi.mock('../../src/service/catalog/WishlistService', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../src/service/catalog/WishlistService')>();
  return {
    ...actual,
    listWishlist: (...args: unknown[]) => listWishlistMock(...args),
    updateWishlistItem: (...args: unknown[]) => updateWishlistItemMock(...args),
    deleteWishlistItem: (...args: unknown[]) => deleteWishlistItemMock(...args),
  };
});

vi.mock('../../src/service/catalog/DiscCatalogService', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../src/service/catalog/DiscCatalogService')>();
  return {
    ...actual,
    createDisc: (...args: unknown[]) => createDiscMock(...args),
    getRelease: vi.fn().mockResolvedValue(null),
  };
});

const ITEMS = [
  { id: 'a', title: 'Heat', format: 'Blu-ray', year: '1995', barcode: '085391163121', notes: 'the 4K one', phoneOnly: 'x' },
  { id: 'b', title: 'Alien' },
];

const renderPage = () => render(<NotificationProvider><WishlistPage /></NotificationProvider>);

describe('wishlist edit and "I bought it"', () => {
  beforeEach(() => {
    listWishlistMock.mockReset().mockResolvedValue(ITEMS);
    updateWishlistItemMock.mockReset();
    deleteWishlistItemMock.mockReset().mockResolvedValue(undefined);
    createDiscMock.mockReset();
  });

  it('edits an item with its fields filled in, and shows the saved version', async () => {
    updateWishlistItemMock.mockResolvedValue({ ...ITEMS[0], title: 'Heat (1995)', year: '1995' });
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Edit Heat' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Edit Wishlist Item')).toBeInTheDocument();
    expect(within(dialog).getByLabelText('Barcode')).toHaveValue('085391163121');
    expect(within(dialog).getByLabelText('Year')).toHaveValue('1995');
    fireEvent.change(within(dialog).getByLabelText('Title', { exact: false }), { target: { value: 'Heat (1995)' } });
    fireEvent.change(within(dialog).getByLabelText('Notes'), { target: { value: '' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(updateWishlistItemMock).toHaveBeenCalledWith('a', {
      title: 'Heat (1995)', format: 'Blu-ray', year: '1995', barcode: '085391163121', imdbId: undefined, notes: undefined,
    }));
    expect(await screen.findByText('Heat (1995)')).toBeInTheDocument();
  });

  it('"I bought it" opens the new-disc dialog filled in and removes the item once the disc is saved', async () => {
    createDiscMock.mockResolvedValue({ id: 'd1', title: 'Heat' });
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'I bought Heat' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('New Disc')).toBeInTheDocument();
    expect(within(dialog).getByLabelText('Title', { exact: false })).toHaveValue('Heat');
    expect(within(dialog).getByLabelText('Barcode')).toHaveValue('085391163121');
    expect(within(dialog).queryByRole('button', { name: /add another/i })).toBeNull();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create Disc' }));
    await waitFor(() => expect(createDiscMock).toHaveBeenCalled());
    expect(createDiscMock.mock.calls[0][0]).toMatchObject({ title: 'Heat', barcode: '085391163121', format: 'BLURAY' });
    await waitFor(() => expect(deleteWishlistItemMock).toHaveBeenCalledWith('a'));
    await waitFor(() => expect(screen.queryByRole('button', { name: 'I bought Heat' })).not.toBeInTheDocument());
    expect(screen.getByText('Alien')).toBeInTheDocument();
  });

  it('keeps the item when the disc dialog is cancelled', async () => {
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'I bought Heat' }));
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(createDiscMock).not.toHaveBeenCalled();
    expect(deleteWishlistItemMock).not.toHaveBeenCalled();
  });
});

describe('wishlist to disc', () => {
  it('maps free-text formats to disc formats', () => {
    expect(wishlistDiscFormat('Blu-ray')).toBe('BLURAY');
    expect(wishlistDiscFormat('4K Blu-ray')).toBe('UHD_BLURAY');
    expect(wishlistDiscFormat('HD DVD')).toBe('HD_DVD');
    expect(wishlistDiscFormat('dvd')).toBe('DVD');
    expect(wishlistDiscFormat('VHS')).toBeUndefined();
    expect(wishlistDiscFormat(undefined)).toBeUndefined();
  });

  it('fills title, barcode and format', () => {
    expect(wishlistDiscDraft({ id: 'a', title: 'Heat', format: 'DVD', barcode: '12345678', year: '1995' }))
      .toEqual({ title: 'Heat', barcode: '12345678', format: 'DVD' });
    expect(wishlistDiscDraft({ id: 'b', title: 'Alien' })).toEqual({ title: 'Alien', barcode: undefined, format: undefined });
  });
});
