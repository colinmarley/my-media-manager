/** U12: "Capture a tape" is in the sidebar only once tape capture is set up or in use. */
import React from 'react';
import { render, screen, waitFor, act } from '@testing-library/react';
import { vi, describe, it, expect, beforeEach } from 'vitest';

let mockPathname = '/dashboard';
const availability = vi.fn();

vi.mock('next/navigation', () => ({
  usePathname: () => mockPathname,
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
}));
vi.mock('next/link', () => ({
  default: React.forwardRef<HTMLAnchorElement, any>(({ href, children, ...rest }, ref) => (
    <a ref={ref} href={typeof href === 'string' ? href : href.pathname} {...rest}>{children}</a>
  )),
}));
vi.mock('@/store/useAuthenticationStore', () => ({
  default: () => ({ authenticated: false, checkSession: vi.fn(), logout: vi.fn() }),
}));
vi.mock('@/service/disc-ripper/DiscRipperService', () => ({
  DiscRipperService: { listJobs: () => Promise.resolve([]) },
}));
vi.mock('@/service/tape-ingest/TapeIngestService', () => ({
  default: { getAvailability: () => availability() },
}));

import AppShell from '@/components/shell/AppShell';
import { getNavGroups } from '@/components/shell/navConfig';
import { refreshTapeCaptureVisible, resetTapeCaptureVisible } from '@/hooks/shell/useTapeCaptureVisible';

const desktop = () => Object.defineProperty(window, 'matchMedia', {
  writable: true,
  configurable: true,
  value: (query: string) => ({
    matches: /min-width/.test(query), media: query, onchange: null,
    addListener: vi.fn(), removeListener: vi.fn(), addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn(),
  }),
});

const tapeLink = () => screen.queryByRole('link', { name: /Capture a tape/ });
const renderShell = () => render(<AppShell><div>page</div></AppShell>);

describe('Capture a tape in the sidebar', () => {
  beforeEach(() => {
    resetTapeCaptureVisible();
    availability.mockReset();
    mockPathname = '/dashboard';
    desktop();
  });

  it('is hidden until tape capture is set up', async () => {
    availability.mockResolvedValue({ inUse: false, folderSet: false, hasTapes: false, hasSessions: false });
    renderShell();
    await waitFor(() => expect(availability).toHaveBeenCalled());
    await screen.findByRole('link', { name: /Rip a disc/ });
    expect(tapeLink()).toBeNull();
  });

  it('is shown when a folder is set or a tape exists', async () => {
    availability.mockResolvedValue({ inUse: true, folderSet: false, hasTapes: true, hasSessions: false });
    renderShell();
    expect(await screen.findByRole('link', { name: /Capture a tape/ })).toHaveAttribute('href', '/tape');
  });

  it('is shown when the server cannot answer (an older backend)', async () => {
    availability.mockRejectedValue(new Error('API error 404'));
    renderShell();
    expect(await screen.findByRole('link', { name: /Capture a tape/ })).toBeInTheDocument();
  });

  it('is shown on the tape page itself, which works by URL', async () => {
    availability.mockResolvedValue({ inUse: false, folderSet: false, hasTapes: false, hasSessions: false });
    mockPathname = '/tape';
    renderShell();
    expect(await screen.findByRole('link', { name: /Capture a tape/ })).toBeInTheDocument();
  });

  it('appears once the tape settings are saved with a folder', async () => {
    availability.mockResolvedValue({ inUse: false, folderSet: false, hasTapes: false, hasSessions: false });
    renderShell();
    await waitFor(() => expect(availability).toHaveBeenCalledTimes(1));
    expect(tapeLink()).toBeNull();
    availability.mockResolvedValue({ inUse: true, folderSet: true, hasTapes: false, hasSessions: false });
    await act(async () => { await refreshTapeCaptureVisible(); });
    expect(await screen.findByRole('link', { name: /Capture a tape/ })).toBeInTheDocument();
  });
});

describe('getNavGroups', () => {
  it('leaves out hidden items and empty groups', () => {
    const ids = getNavGroups(undefined, ['tape-capture']).flatMap((g) => g.items.map((i) => i.id));
    expect(ids).not.toContain('tape-capture');
    expect(ids).toContain('rip-disc');
    expect(getNavGroups([{ id: 'x', label: 'X', items: [{ id: 'a', label: 'A', href: '/a', icon: (() => null) as never }] }], ['a']))
      .toEqual([]);
  });
});
