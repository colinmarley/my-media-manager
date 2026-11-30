/**
 * U15: a title's page reads "Titles / <name>" in the top bar, not "Titles" twice.
 * U18: the top bar's control is a sign-in menu (no avatar implying user accounts).
 */
import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ThemeProvider } from '@mui/material/styles';
import theme from '@/app/theme';

let mockPathname = '/titles/movie/m1';
const push = vi.fn();

vi.mock('next/navigation', () => ({
  usePathname: () => mockPathname,
  useSearchParams: () => new URLSearchParams(''),
  useRouter: () => ({ push, replace: vi.fn(), refresh: vi.fn() }),
}));

vi.mock('next/link', () => ({
  default: React.forwardRef<HTMLAnchorElement, any>(({ href, children, ...rest }, ref) => (
    <a ref={ref} href={typeof href === 'string' ? href : href.pathname} {...rest}>{children}</a>
  )),
}));

const logout = vi.hoisted(() => vi.fn());
vi.mock('@/store/useAuthenticationStore', () => ({
  default: () => ({ authenticated: true, sessionChecked: true, checkSession: vi.fn(), logout }),
}));

vi.mock('@/service/disc-ripper/DiscRipperService', () => ({
  DiscRipperService: { listJobs: vi.fn(async () => []) },
}));

const getAttentionSummary = vi.hoisted(() => vi.fn());
vi.mock('@/service/attention/AttentionService', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/attention/AttentionService')>();
  return { ...actual, default: { ...actual.default, getSummary: getAttentionSummary } };
});

import AppShell from '@/components/shell/AppShell';
import useShellPageName from '@/hooks/shell/useShellPageName';
import useShellStore from '@/store/useShellStore';
import { resetAttentionSummaryStore } from '@/hooks/attention/useAttentionSummary';
import { attentionSummary } from '../utils/attentionFixtures';

function NamedPage({ name }: { name: string | null }) {
  useShellPageName(name);
  return <p>title page</p>;
}

const renderShell = (child: React.ReactNode) => render(<ThemeProvider theme={theme}><AppShell>{child}</AppShell></ThemeProvider>);
const header = () => screen.getByRole('banner');

describe('top bar breadcrumb', () => {
  beforeEach(() => {
    mockPathname = '/titles/movie/m1';
    useShellStore.setState({ collapsed: false, mobileOpen: false, hydrated: false, pageName: null });
    resetAttentionSummaryStore();
    getAttentionSummary.mockReset().mockResolvedValue(attentionSummary());
  });

  afterEach(() => resetAttentionSummaryStore());

  it('shows the title\'s name after a link back to Titles', () => {
    renderShell(<NamedPage name="Alien" />);

    expect(within(header()).getByTestId('shell-page-title')).toHaveTextContent('Alien');
    expect(within(header()).getByRole('link', { name: 'Titles' })).toHaveAttribute('href', '/titles');
    expect(within(header()).queryByText('Collection')).not.toBeInTheDocument();
  });

  it('goes back to the section name once the page is gone', () => {
    const { rerender } = renderShell(<NamedPage name="Alien" />);
    rerender(<ThemeProvider theme={theme}><AppShell><p>other</p></AppShell></ThemeProvider>);

    expect(within(header()).getByTestId('shell-page-title')).toHaveTextContent('Titles');
    expect(within(header()).getByText('Collection')).toBeInTheDocument();
    expect(useShellStore.getState().pageName).toBeNull();
  });

  it('keeps the plain title on the list page itself', () => {
    mockPathname = '/titles';
    renderShell(<NamedPage name="Alien" />);
    expect(within(header()).getByTestId('shell-page-title')).toHaveTextContent('Titles');
  });
});

describe('top bar sign-in menu', () => {
  beforeEach(() => {
    mockPathname = '/dashboard';
    useShellStore.setState({ pageName: null });
    resetAttentionSummaryStore();
    getAttentionSummary.mockReset().mockResolvedValue(attentionSummary());
    logout.mockReset().mockResolvedValue(undefined);
    push.mockReset();
    vi.stubEnv('NEXT_PUBLIC_APP_VERSION', '1.2.3');
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    resetAttentionSummaryStore();
  });

  it('offers Change passphrase, Sign out and the version, and no "U" avatar', async () => {
    renderShell(<p>home</p>);

    expect(within(header()).queryByText('U')).not.toBeInTheDocument();
    fireEvent.click(within(header()).getByRole('button', { name: 'Passphrase and sign out' }));

    const menu = await screen.findByRole('menu');
    expect(within(menu).getByRole('menuitem', { name: 'Change passphrase' })).toHaveAttribute('href', '/settings?tab=security');
    expect(within(menu).getByText('Version 1.2.3')).toBeInTheDocument();

    await act(async () => {
      fireEvent.click(within(menu).getByRole('menuitem', { name: 'Sign out' }));
    });
    await waitFor(() => expect(logout).toHaveBeenCalledTimes(1));
    expect(push).toHaveBeenCalledWith('/login');
  });

  it('leaves the version out when the build did not set one', async () => {
    vi.stubEnv('NEXT_PUBLIC_APP_VERSION', '');
    renderShell(<p>home</p>);
    fireEvent.click(within(header()).getByRole('button', { name: 'Passphrase and sign out' }));
    const menu = await screen.findByRole('menu');
    expect(within(menu).queryByText(/Version/)).not.toBeInTheDocument();
  });
});
