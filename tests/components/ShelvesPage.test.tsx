import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('next/link', () => ({
  default: React.forwardRef<HTMLAnchorElement, any>(({ href, children, ...rest }, ref) => (
    <a ref={ref} href={typeof href === 'string' ? href : href.pathname} {...rest}>{children}</a>
  )),
}));

const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
const route = vi.hoisted(() => ({ params: { type: 'box', id: 'MED0001' } }));
vi.mock('next/navigation', () => ({ useRouter: () => router, useParams: () => route.params }));

const api = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn(), post: vi.fn(), delete: vi.fn() }));
vi.mock('@/service/api/apiClient', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/api/apiClient')>();
  return { ...actual, api };
});
vi.mock('qrcode', () => ({ default: { toString: vi.fn(async (text: string) => `<svg data-text="${text}"></svg>`) } }));

import ShelvesPage from '@/app/shelves/page';
import ShelfPage from '@/app/shelves/[type]/[id]/page';
import { NotificationProvider } from '@/context/NotificationContext';
import {
  fillLabel, locationHref, locationQrText, nextStorageId, storageTypeFromRoute,
} from '@/service/catalog/StorageLocationService';

const box = (id: string, extra: Record<string, unknown> = {}) => ({
  storageType: 'Box', storageId: id, name: null, capacity: null, notes: null, discCount: 0, tapeCount: 0, itemCount: 0, ...extra,
});

let locations: ReturnType<typeof box>[] = [];
let discs: Record<string, unknown>[] = [];

const serve = () => {
  api.get.mockImplementation(async (path: string) => {
    if (path === '/api/storage-locations') return locations;
    if (path === '/api/catalog/discs') return discs;
    if (path === '/api/catalog/tapes') return [];
    throw new Error(`unexpected GET ${path}`);
  });
};

const show = (ui: React.ReactElement) => render(<NotificationProvider>{ui}</NotificationProvider>);

describe('storage location helpers', () => {
  it('finds the next free ID across boxes and binders', () => {
    expect(nextStorageId([])).toBe('MED0001');
    expect(nextStorageId([{ storageId: 'MED0007' }, { storageId: 'med0012' }, { storageId: 'Shelf A' }])).toBe('MED0013');
  });

  it('labels, links and QR text', () => {
    expect(fillLabel({ itemCount: 1, capacity: null })).toBe('1 item');
    expect(fillLabel({ itemCount: 12, capacity: 40 })).toBe('12 of 40');
    expect(locationHref('Binder', 'MED0002')).toBe('/shelves/binder/MED0002');
    expect(storageTypeFromRoute('BOX')).toBe('Box');
    expect(storageTypeFromRoute('shelf')).toBeNull();
    expect(locationQrText('Box', 'MED0001')).toBe('mmm-location:Box:MED0001');
  });
});

describe('Shelves page', () => {
  beforeEach(() => {
    Object.values(api).forEach((fn) => fn.mockReset());
    router.push.mockReset();
    locations = [box('MED0001', { name: 'Hall cupboard', capacity: 40, discCount: 12, itemCount: 12 }), box('MED0002')];
    discs = [{ id: 'd1', title: 'Heat', storageType: 'Box', storageId: 'MED0001' }, { id: 'd2', title: 'Ronin' }, { id: 'd3', title: 'Alien' }];
    serve();
  });

  it('lists boxes with how full they are and says how many discs have no location', async () => {
    show(<ShelvesPage />);
    const link = await screen.findByRole('link', { name: 'Box MED0001' });
    expect(link).toHaveAttribute('href', '/shelves/box/MED0001');
    const row = link.closest('tr') as HTMLElement;
    expect(within(row).getByText('Hall cupboard')).toBeInTheDocument();
    expect(within(row).getByText('12 of 40')).toBeInTheDocument();
    expect(await screen.findByText(/2 of your 3 discs and tapes have no location yet/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Show them' })).toHaveAttribute('href', '/discs?location=none');
    expect(screen.getByRole('link', { name: 'Print labels' })).toHaveAttribute('href', '/shelves/labels');
  });

  it('creates a box on the next free ID and opens it', async () => {
    api.put.mockResolvedValue({});
    show(<ShelvesPage />);
    await screen.findByRole('link', { name: 'Box MED0001' });
    fireEvent.click(screen.getByRole('button', { name: 'New box or binder' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByRole('textbox', { name: 'ID' })).toHaveValue('MED0003');
    fireEvent.change(within(dialog).getByRole('textbox', { name: 'Name' }), { target: { value: 'Attic' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create' }));
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/storage-locations/Box/MED0003', { name: 'Attic' }));
    expect(router.push).toHaveBeenCalledWith('/shelves/box/MED0003');
  });

  it('refuses an ID that is taken', async () => {
    show(<ShelvesPage />);
    await screen.findByRole('link', { name: 'Box MED0001' });
    fireEvent.click(screen.getByRole('button', { name: 'New box or binder' }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByRole('textbox', { name: 'ID' }), { target: { value: 'med0002' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create' }));
    expect(await within(dialog).findByText('MED0002 is already in use. Pick another ID.')).toBeInTheDocument();
    expect(api.put).not.toHaveBeenCalled();
  });

  it('offers a first step when there is nothing yet', async () => {
    locations = [];
    discs = [];
    show(<ShelvesPage />);
    expect(await screen.findByText('No boxes or binders yet')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Print labels' })).not.toBeInTheDocument();
  });
});

describe('Shelf page', () => {
  beforeEach(() => {
    Object.values(api).forEach((fn) => fn.mockReset());
    router.push.mockReset();
    router.replace.mockReset();
    route.params = { type: 'box', id: 'MED0001' };
    locations = [box('MED0001', { name: 'Hall cupboard', discCount: 1, itemCount: 1 }), box('MED0002')];
    discs = [{ id: 'd1', title: 'Heat', format: 'BLURAY', storageType: 'Box', storageId: 'MED0001' }, { id: 'd2', title: 'Ronin', format: 'DVD' }];
    serve();
  });

  it('shows what is in the box, its label, and takes a disc out', async () => {
    api.put.mockResolvedValue({});
    show(<ShelfPage />);
    expect(await screen.findByRole('heading', { level: 1, name: 'Box MED0001' })).toBeInTheDocument();
    expect(await screen.findByRole('link', { name: 'Heat' })).toHaveAttribute('href', '/discs/discs/d1');
    expect(screen.queryByRole('link', { name: 'Ronin' })).not.toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'QR code for Box MED0001' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Print label' })).toHaveAttribute('href', '/shelves/labels?only=Box%3AMED0001');

    fireEvent.click(screen.getByRole('button', { name: 'Take Heat out of Box MED0001' }));
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/catalog/discs/d1?merge=true', { storageType: null, storageId: null }));
  });

  it('files discs that have no location', async () => {
    api.put.mockResolvedValue({});
    show(<ShelfPage />);
    await screen.findByRole('link', { name: 'Heat' });
    fireEvent.click(screen.getByRole('button', { name: 'Put discs here' }));
    const dialog = await screen.findByRole('dialog');
    const list = within(dialog).getByRole('list', { name: 'Discs and tapes without a location' });
    expect(within(list).queryByText('Heat')).not.toBeInTheDocument();
    fireEvent.click(within(list).getByText('Ronin'));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Put 1 here' }));
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/catalog/discs/d2?merge=true', { storageType: 'Box', storageId: 'MED0001' }));
  });

  it('changes the ID and moves to the new address', async () => {
    api.post.mockResolvedValue({ moved: 1, to: 'MED0009' });
    show(<ShelfPage />);
    await screen.findByRole('link', { name: 'Heat' });
    fireEvent.click(screen.getByRole('button', { name: 'Change ID' }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByRole('textbox', { name: 'New ID' }), { target: { value: 'med0009' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Change ID' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/storage-locations/Box/MED0001/rename', { newId: 'MED0009' }));
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith('/shelves/box/MED0009'));
  });

  it('says so when the address names no box', async () => {
    route.params = { type: 'box', id: 'MED0404' };
    show(<ShelfPage />);
    expect(await screen.findByText('There is no Box MED0404')).toBeInTheDocument();
  });
});
