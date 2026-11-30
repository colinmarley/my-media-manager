/** M4: the phone's "Rip next" queue (ripQueuedAt) on the Rip page and in Discs & Tapes. */
import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';

import { NotificationProvider } from '@/context/NotificationContext';
import type { CatalogDisc } from '@/types/catalog/Disc.type';
import { ripQueue, setRipQueued } from '@/service/catalog/DiscCatalogService';
import RipNextList from '@/app/rip/_components/RipNextList';
import PhysicalMediaPage from '@/app/discs/page';
import DiscEditDialog from '@/app/discs/_components/DiscEditDialog';

const discsState: { discs: CatalogDisc[]; refetch: ReturnType<typeof vi.fn> } = { discs: [], refetch: vi.fn() };
vi.mock('@/hooks/catalog/useDiscs', () => ({
  default: () => ({ discs: discsState.discs, loading: false, error: null, refetch: discsState.refetch }),
}));
vi.mock('@/hooks/catalog/useTapes', () => ({
  default: () => ({ tapes: [], loading: false, error: null, refetch: vi.fn() }),
}));

const disc = (overrides: Partial<CatalogDisc>): CatalogDisc => ({
  id: 'd', title: 'Disc', videoFiles: [], imageFiles: [], isPartOfSet: false, isRentalDisc: false,
  containsSpecialFeatures: false, linkedFileCount: 0, ...overrides,
} as CatalogDisc);

const DISCS = [
  disc({ id: 'new', title: 'Alien', format: 'DVD', ripQueuedAt: '2026-11-20T10:00:00Z' }),
  disc({ id: 'old', title: 'Heat', format: 'BLURAY', storageType: 'Box', storageId: 'MED0001', ripQueuedAt: '2026-11-01T10:00:00Z' }),
  disc({ id: 'none', title: 'Zodiac', format: 'DVD' }),
  disc({ id: 'cleared', title: 'Brazil', ripQueuedAt: null }),
];

function mockFetch(body: unknown = {}) {
  return vi.spyOn(global, 'fetch').mockResolvedValue({
    ok: true, status: 200, json: async () => body, text: async () => JSON.stringify(body),
  } as Response);
}

beforeEach(() => {
  discsState.discs = DISCS;
  discsState.refetch = vi.fn().mockResolvedValue(undefined);
});
afterEach(() => vi.restoreAllMocks());

describe('rip queue helpers', () => {
  it('lists flagged discs oldest flag first', async () => {
    expect(ripQueue(DISCS).map((d) => d.id)).toEqual(['old', 'new']);
  });

  it('sends only ripQueuedAt, as a partial update', async () => {
    const fetchMock = mockFetch({ id: 'd1' });
    await setRipQueued('d1', true, new Date('2026-11-30T08:00:00Z'));
    await setRipQueued('d1', false);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/backend/api/catalog/discs/d1?merge=true');
    expect((init as RequestInit).method).toBe('PUT');
    expect(JSON.parse((init as RequestInit).body as string)).toEqual({ ripQueuedAt: '2026-11-30T08:00:00.000Z' });
    expect(JSON.parse((fetchMock.mock.calls[1][1] as RequestInit).body as string)).toEqual({ ripQueuedAt: null });
  });
});

describe('Rip next on the Rip page', () => {
  it('shows the queue oldest first with format, location and when it was queued', async () => {
    render(<NotificationProvider><RipNextList /></NotificationProvider>);
    const rows = within(screen.getByRole('list', { name: 'Rip next' })).getAllByRole('listitem');
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent('Heat');
    expect(rows[0]).toHaveTextContent('BLURAY · Box MED0001 · queued');
    expect(rows[1]).toHaveTextContent('Alien');
    expect(rows[1]).toHaveTextContent('No location');
    expect(screen.getByText('Rip next (2)')).toBeInTheDocument();
  });

  it('takes a disc off the queue with a partial update', async () => {
    const fetchMock = mockFetch({ id: 'old' });
    render(<NotificationProvider><RipNextList /></NotificationProvider>);
    fireEvent.click(screen.getByRole('button', { name: 'Remove Heat from Rip next' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/backend/api/catalog/discs/old?merge=true');
    expect(JSON.parse((init as RequestInit).body as string)).toEqual({ ripQueuedAt: null });
    await waitFor(() => expect(discsState.refetch).toHaveBeenCalled());
  });

  it('shows nothing when no disc is queued', async () => {
    discsState.discs = [disc({ id: 'none', title: 'Zodiac' })];
    const { container } = render(<NotificationProvider><RipNextList /></NotificationProvider>);
    expect(container).toBeEmptyDOMElement();
  });
});

describe('Rip next in Discs & Tapes', () => {
  it('adds and removes the flag from the list', async () => {
    const fetchMock = mockFetch({});
    render(<NotificationProvider><PhysicalMediaPage /></NotificationProvider>);
    expect(screen.getAllByText('Rip next').length).toBeGreaterThan(0);
    fireEvent.click(screen.getByLabelText('Add to Rip next: Zodiac'));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    expect(fetchMock.mock.calls[0][0]).toBe('/api/backend/api/catalog/discs/none?merge=true');
    expect(Object.keys(JSON.parse((fetchMock.mock.calls[0][1] as RequestInit).body as string))).toEqual(['ripQueuedAt']);
    fireEvent.click(screen.getByLabelText('Remove from Rip next: Heat'));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(JSON.parse((fetchMock.mock.calls[1][1] as RequestInit).body as string)).toEqual({ ripQueuedAt: null });
  });

  it('keeps the flag when a disc is edited (the edit is partial and does not touch it)', async () => {
    const fetchMock = mockFetch({ id: 'old', title: 'Heat' });
    render(<DiscEditDialog open disc={DISCS[1]} onClose={vi.fn()} onSaved={vi.fn()} />);
    fireEvent.click(screen.getByText('Save Changes'));
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    const put = fetchMock.mock.calls.find(([, init]) => (init as RequestInit | undefined)?.method === 'PUT');
    expect(put![0]).toBe('/api/backend/api/catalog/discs/old?merge=true');
    expect(JSON.parse((put![1] as RequestInit).body as string)).not.toHaveProperty('ripQueuedAt');
  });
});

describe('Discs & Tapes at phone width', () => {
  const original = window.matchMedia;
  afterEach(() => { window.matchMedia = original; });

  it('shows cards with title first, a sort menu, and the same actions', async () => {
    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
      matches: /max-width/.test(query), media: query, onchange: null,
      addListener: vi.fn(), removeListener: vi.fn(), addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn(),
    })) as unknown as typeof window.matchMedia;
    render(<NotificationProvider><PhysicalMediaPage /></NotificationProvider>);
    await waitFor(() => expect(screen.queryByRole('table')).toBeNull());
    const cards = Array.from(screen.getByLabelText('Discs').querySelectorAll(':scope > li')) as HTMLElement[];
    expect(cards.map((c) => c.querySelector('a')?.textContent)).toEqual(['Alien', 'Brazil', 'Heat', 'Zodiac']);
    expect(cards[2]).toHaveTextContent('Location: Box MED0001');
    fireEvent.click(screen.getByLabelText('Sorted ascending, sort descending'));
    const flipped = Array.from(screen.getByLabelText('Discs').querySelectorAll(':scope > li')) as HTMLElement[];
    expect(flipped[0].querySelector('a')?.textContent).toBe('Zodiac');
    fireEvent.click(within(flipped[0]).getByLabelText('Edit Zodiac'));
    expect(await screen.findByText('Edit Disc')).toBeInTheDocument();
  });
});
