import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ThemeProvider } from '@mui/material/styles';
import theme from '@/app/theme';

let mockPathname = '/dashboard';
let mockSearch = '';

vi.mock('next/navigation', () => ({
  usePathname: () => mockPathname,
  useSearchParams: () => new URLSearchParams(mockSearch),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
}));

vi.mock('next/link', () => ({
  default: React.forwardRef<HTMLAnchorElement, any>(({ href, children, ...rest }, ref) => (
    <a ref={ref} href={typeof href === 'string' ? href : href.pathname} {...rest}>
      {children}
    </a>
  )),
}));

vi.mock('@/store/useAuthenticationStore', () => ({
  default: () => ({ authenticated: false, checkSession: vi.fn(), logout: vi.fn() }),
}));

const listJobs = vi.fn();
vi.mock('@/service/disc-ripper/DiscRipperService', () => ({
  DiscRipperService: { listJobs: (...args: unknown[]) => listJobs(...args) },
}));

const getAttentionSummary = vi.hoisted(() => vi.fn());
vi.mock('@/service/attention/AttentionService', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/attention/AttentionService')>();
  return { ...actual, default: { ...actual.default, getSummary: getAttentionSummary } };
});

import AppShell from '@/components/shell/AppShell';
import { resetAttentionSummaryStore } from '@/hooks/attention/useAttentionSummary';
import { ApiError } from '@/service/api/apiClient';
import { attentionSummary } from '../utils/attentionFixtures';
import useShellStore, { SHELL_COLLAPSED_STORAGE_KEY } from '@/store/useShellStore';
import { findActiveNavItem, getNavGroups } from '@/components/shell/navConfig';

function setDesktop(matches: boolean) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    configurable: true,
    value: (query: string) => ({
      matches,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    }),
  });
}

function renderShell(props: Partial<React.ComponentProps<typeof AppShell>> = {}) {
  return render(
    <ThemeProvider theme={theme}>
      <AppShell {...props}><p>page body</p></AppShell>
    </ThemeProvider>,
  );
}

const nav = () => screen.getByRole('navigation', { name: 'Main' });

describe('AppShell', () => {
  beforeEach(() => {
    mockPathname = '/dashboard';
    mockSearch = '';
    setDesktop(true);
    window.localStorage.clear();
    useShellStore.setState({ collapsed: false, mobileOpen: false, hydrated: false });
    listJobs.mockReset().mockResolvedValue([]);
    resetAttentionSummaryStore();
    getAttentionSummary.mockReset().mockResolvedValue(attentionSummary());
  });

  afterEach(() => {
    vi.useRealTimers();
    resetAttentionSummaryStore();
  });

  it('renders every workflow group and the page content', () => {
    renderShell();
    for (const name of ['Bring in', 'Collection', 'Fix up']) {
      expect(within(nav()).getByRole('heading', { name })).toBeInTheDocument();
    }
    expect(within(nav()).getByRole('link', { name: /^Home$/ })).toHaveAttribute('href', '/dashboard');
    expect(within(nav()).getByRole('link', { name: /Inbox/ })).toHaveAttribute('href', '/inbox');
    expect(within(nav()).getByRole('link', { name: /^Settings$/ })).toHaveAttribute('href', '/settings');
    // Folded into To-Do, the Inbox and Home; Catalog Records was replaced by Edit on a title's page.
    for (const gone of [/Compliance/, /Extras Review/, /^Stats$/, /Catalog Records/]) {
      expect(within(nav()).queryByRole('link', { name: gone })).not.toBeInTheDocument();
    }
    expect(screen.getByText('page body')).toBeInTheDocument();
  });

  it('shows the To-Do item with the shared summary total as its badge', async () => {
    getAttentionSummary.mockResolvedValue(attentionSummary({ needs_rename: 4, needs_review: 2, unprobed: 9 }));
    renderShell();
    const todo = within(nav()).getByRole('link', { name: /To-Do/ });
    expect(todo).toHaveAttribute('href', '/todo');
    // unprobed is not part of `total`.
    expect(await within(todo).findByRole('img', { name: '6 items need attention' })).toHaveTextContent('6');
    expect(getAttentionSummary).toHaveBeenCalledTimes(1);
  });

  it('hides the badge at zero and on a server without the To-Do list', async () => {
    const { unmount } = renderShell();
    await waitFor(() => expect(getAttentionSummary).toHaveBeenCalled());
    expect(within(nav()).getByRole('link', { name: /To-Do/ })).not.toHaveTextContent(/\d/);
    unmount();

    resetAttentionSummaryStore();
    getAttentionSummary.mockRejectedValue(new ApiError(404, 'Not Found'));
    renderShell();
    await waitFor(() => expect(getAttentionSummary).toHaveBeenCalledTimes(2));
    expect(within(nav()).getByRole('link', { name: /To-Do/ })).toBeInTheDocument();
    expect(within(nav()).queryByRole('img', { name: /need attention/ })).not.toBeInTheDocument();
  });

  it('keeps the badge as a dot with an accessible count in the collapsed rail', async () => {
    window.localStorage.setItem(SHELL_COLLAPSED_STORAGE_KEY, '1');
    getAttentionSummary.mockResolvedValue(attentionSummary({ needs_assignment: 1 }));
    renderShell();
    const todo = await within(nav()).findByRole('link', { name: 'To-Do (1 item needs attention)' });
    expect(todo.querySelector('.MuiBadge-dot:not(.MuiBadge-invisible)')).not.toBeNull();
  });

  it('lets an explicit badge override the summary', () => {
    renderShell({ badges: { todo: 4 } });
    expect(within(within(nav()).getByRole('link', { name: /To-Do/ })).getByText('4')).toBeInTheDocument();
  });

  it('marks the active item for nested routes and shows its title in the top bar', () => {
    mockPathname = '/titles/movie/abc';
    renderShell();
    expect(within(nav()).getByRole('link', { name: /^Titles$/ })).toHaveAttribute('aria-current', 'page');
    expect(within(nav()).getByRole('link', { name: /^Home$/ })).not.toHaveAttribute('aria-current');
    expect(screen.getByTestId('shell-page-title')).toHaveTextContent('Titles');
  });

  it('highlights Home on Stats, which has no entry of its own', () => {
    mockPathname = '/stats';
    renderShell();
    expect(within(nav()).getByRole('link', { name: /^Home$/ })).toHaveAttribute('aria-current', 'page');
  });

  it('collapses to an icon rail from the keyboard-operable toggle and remembers it', () => {
    renderShell();
    const toggle = screen.getByRole('button', { name: 'Collapse sidebar' });
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    act(() => { fireEvent.click(toggle); });

    expect(screen.getByRole('button', { name: 'Expand sidebar' })).toHaveAttribute('aria-expanded', 'false');
    expect(within(nav()).queryByText('Wishlist')).not.toBeInTheDocument();
    expect(within(nav()).getByRole('link', { name: 'Wishlist' })).toHaveAttribute('href', '/wishlist');
    expect(window.localStorage.getItem(SHELL_COLLAPSED_STORAGE_KEY)).toBe('1');
  });

  it('restores the collapsed state from localStorage', () => {
    window.localStorage.setItem(SHELL_COLLAPSED_STORAGE_KEY, '1');
    renderShell();
    expect(screen.getByRole('button', { name: 'Expand sidebar' })).toBeInTheDocument();
  });

  it('uses a temporary drawer behind a menu button below md', () => {
    setDesktop(false);
    renderShell();
    expect(screen.queryByRole('navigation', { name: 'Main' })).not.toBeInTheDocument();
    act(() => { fireEvent.click(screen.getByRole('button', { name: 'Open navigation' })); });
    expect(within(nav()).getByRole('link', { name: /^Wishlist$/ })).toHaveAttribute('href', '/wishlist');
  });

  it('links the Glossary from the sidebar footer, also in the collapsed rail', () => {
    mockPathname = '/glossary';
    const { unmount } = renderShell();
    const help = screen.getByRole('navigation', { name: 'Help' });
    const link = within(help).getByRole('link', { name: 'Glossary' });
    expect(link).toHaveAttribute('href', '/glossary');
    expect(link).toHaveAttribute('aria-current', 'page');
    expect(screen.getByTestId('shell-page-title')).toHaveTextContent('Glossary');
    unmount();

    window.localStorage.setItem(SHELL_COLLAPSED_STORAGE_KEY, '1');
    useShellStore.setState({ hydrated: false });
    renderShell();
    expect(within(screen.getByRole('navigation', { name: 'Help' })).getByRole('link', { name: 'Glossary' })).toHaveAttribute('href', '/glossary');
  });

  it('shows the ripper status dot on Rip a disc', async () => {
    listJobs.mockResolvedValue([{ status: 'ripping' }]);
    renderShell();
    expect(await within(nav()).findByRole('img', { name: 'Ripping' })).toHaveAttribute('data-tone', 'warning');
  });
});

describe('findActiveNavItem', () => {
  const groups = getNavGroups();

  it.each([
    ['/dashboard', null, 'home'],
    ['/stats', null, 'home'],
    ['/discs/discs/1', null, 'physical-media'],
    ['/admin', null, null],
    ['/inbox', 'extras', 'inbox'],
    ['/todo', null, 'todo'],
    ['/rip', null, 'rip-disc'],
    ['/settings', null, 'settings'],
    ['/nowhere', null, null],
  ])('%s ?view=%s -> %s', (pathname, view, expected) => {
    expect(findActiveNavItem(groups, pathname, view)).toBe(expected);
  });
});
