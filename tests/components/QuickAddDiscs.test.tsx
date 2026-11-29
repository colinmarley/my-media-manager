import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const discs = vi.hoisted(() => ({ createDisc: vi.fn(), searchDiscs: vi.fn() }));
const lookup = vi.hoisted(() => ({ lookupUpc: vi.fn() }));

vi.mock('@/service/catalog/DiscCatalogService', () => discs);
vi.mock('@/service/catalog/DiscLookupService', () => lookup);

import QuickAddDiscs from '@/app/discs/_components/QuickAddDiscs';

const barcode = () => screen.getByRole('textbox', { name: 'Barcode' });
const title = () => screen.getByRole('textbox', { name: 'Title' });
const enter = (element: HTMLElement) => fireEvent.keyDown(element, { key: 'Enter' });

const setup = (props: Partial<React.ComponentProps<typeof QuickAddDiscs>> = {}) => {
  const onAdded = vi.fn();
  render(<QuickAddDiscs open onClose={vi.fn()} onAdded={onAdded} {...props} />);
  return { onAdded };
};

describe('QuickAddDiscs', () => {
  beforeEach(() => {
    discs.createDisc.mockReset().mockImplementation(async (data) => ({ id: `d${discs.createDisc.mock.calls.length}`, ...data }));
    discs.searchDiscs.mockReset().mockResolvedValue([]);
    lookup.lookupUpc.mockReset().mockResolvedValue({ found: true, code: '0123456789012', title: 'Heat', format: 'BLURAY', looksLikeMedia: true });
  });

  it('looks a barcode up on Enter, saves on the next Enter and returns to the barcode field', async () => {
    const { onAdded } = setup({ location: { storageType: 'Box', storageId: 'MED0003' } });
    fireEvent.change(barcode(), { target: { value: '0123456789012' } });
    enter(barcode());

    await waitFor(() => expect(title()).toHaveValue('Heat'));
    expect(screen.getByText('Found. Check the title, then press Enter to save.')).toBeInTheDocument();
    await waitFor(() => expect(title()).toHaveFocus());

    enter(title());
    await waitFor(() => expect(discs.createDisc).toHaveBeenCalledTimes(1));
    expect(discs.createDisc.mock.calls[0][0]).toMatchObject({
      title: 'Heat', barcode: '0123456789012', format: 'BLURAY', storageType: 'Box', storageId: 'MED0003',
    });
    expect(await screen.findByText('Saved "Heat". Scan the next disc.')).toBeInTheDocument();
    expect(barcode()).toHaveValue('');
    expect(title()).toHaveValue('');
    await waitFor(() => expect(barcode()).toHaveFocus());
    expect(within(screen.getByRole('list', { name: 'Discs added now' })).getByText('Heat')).toBeInTheDocument();
    expect(onAdded).toHaveBeenCalledTimes(1);
  });

  it('warns about a barcode you already own and adds a second copy only on another Enter', async () => {
    discs.searchDiscs.mockResolvedValue([{ id: 'old', title: 'Heat (first copy)' }]);
    setup();
    fireEvent.change(barcode(), { target: { value: '0123456789012' } });
    enter(barcode());
    expect(await screen.findByText(/You already have a disc with this barcode: Heat \(first copy\)/)).toBeInTheDocument();
    expect(discs.createDisc).not.toHaveBeenCalled();

    enter(title());
    await waitFor(() => expect(discs.createDisc).toHaveBeenCalledTimes(1));
  });

  it('lets a disc without a barcode be typed: Enter on the empty field moves to the title', async () => {
    setup();
    enter(barcode());
    await waitFor(() => expect(title()).toHaveFocus());
    expect(lookup.lookupUpc).not.toHaveBeenCalled();

    fireEvent.change(title(), { target: { value: 'Home movies 1994' } });
    enter(title());
    await waitFor(() => expect(discs.createDisc).toHaveBeenCalledTimes(1));
    expect(discs.createDisc.mock.calls[0][0]).toMatchObject({ title: 'Home movies 1994', storageType: null, storageId: null });
    expect(discs.createDisc.mock.calls[0][0].barcode).toBeUndefined();
  });

  it('says when nothing is found and does not save a wrong barcode or an empty title', async () => {
    lookup.lookupUpc.mockResolvedValue({ found: false, code: '0123456789012' });
    setup();
    fireEvent.change(barcode(), { target: { value: '12' } });
    enter(barcode());
    expect(await screen.findByText(/A barcode is 8 to 14 digits/)).toBeInTheDocument();
    expect(lookup.lookupUpc).not.toHaveBeenCalled();

    fireEvent.change(barcode(), { target: { value: '0123456789012' } });
    enter(barcode());
    expect(await screen.findByText('Nothing found for 0123456789012. Type the title, then press Enter.')).toBeInTheDocument();
    enter(title());
    expect(await screen.findByText('Type a title first.')).toBeInTheDocument();
    expect(discs.createDisc).not.toHaveBeenCalled();
  });
});
