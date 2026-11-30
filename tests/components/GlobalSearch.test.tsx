import React from 'react';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ThemeProvider } from '@mui/material/styles';
import theme from '@/app/theme';

const push = vi.hoisted(() => vi.fn());
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push, replace: vi.fn(), refresh: vi.fn() }),
}));

vi.mock('next/link', () => ({
  default: React.forwardRef<HTMLAnchorElement, any>(({ href, children, ...rest }, ref) => (
    <a ref={ref} href={typeof href === 'string' ? href : href.pathname} {...rest}>{children}</a>
  )),
}));

const searchEverything = vi.hoisted(() => vi.fn());
vi.mock('@/service/search/SearchService', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/search/SearchService')>();
  return { ...actual, searchEverything };
});

import GlobalSearch, { SEARCH_DEBOUNCE_MS } from '@/components/shell/GlobalSearch';

const RESPONSE = {
  query: 'alien',
  groups: [
    {
      kind: 'titles', label: 'Titles', more: true,
      items: [
        { kind: 'title', id: 'm1', mediaType: 'movie', title: 'Alien', year: '1979' },
        { kind: 'title', id: 's1', mediaType: 'series', title: 'Resident Alien', year: '2021' },
      ],
    },
    { kind: 'discs', label: 'Discs & Tapes', more: false, items: [] },
    {
      kind: 'files', label: 'Library files', more: false,
      items: [{
        kind: 'file', id: 'f1', fileName: 'Alien (1979).mkv', location: 'library', role: 'main', seasonNumber: null,
        episodeNumber: null, missing: false, discId: null, tapeId: null, title: { id: 'm1', mediaType: 'movie', title: 'Alien' },
      }],
    },
    {
      kind: 'locations', label: 'Shelves', more: false,
      items: [{ kind: 'location', storageType: 'Box', storageId: 'MED0001', name: 'Alien box' }],
    },
  ],
};

function setPhone(matches: boolean) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    configurable: true,
    value: (query: string) => ({
      matches, media: query, onchange: null, addListener: vi.fn(), removeListener: vi.fn(),
      addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn(),
    }),
  });
}

const renderSearch = () => render(<ThemeProvider theme={theme}><GlobalSearch /></ThemeProvider>);

async function typeAndWait(input: HTMLElement, value: string) {
  fireEvent.change(input, { target: { value } });
  await act(async () => {
    vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS + 10);
  });
  await act(async () => {
    await Promise.resolve();
  });
}

describe('GlobalSearch', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    setPhone(false);
    push.mockReset();
    searchEverything.mockReset().mockResolvedValue(RESPONSE);
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('waits for two characters and debounces the request', async () => {
    renderSearch();
    const input = screen.getByRole('combobox', { name: 'Search' });
    fireEvent.focus(input);
    await typeAndWait(input, 'a');
    expect(searchEverything).not.toHaveBeenCalled();
    expect(screen.getByText('Type at least 2 characters.')).toBeInTheDocument();

    fireEvent.change(input, { target: { value: 'al' } });
    fireEvent.change(input, { target: { value: 'ali' } });
    await typeAndWait(input, 'alien');
    expect(searchEverything).toHaveBeenCalledTimes(1);
    expect(searchEverything).toHaveBeenCalledWith('alien');
  });

  it('shows grouped results that link to the existing pages, skipping empty groups', async () => {
    renderSearch();
    const input = screen.getByRole('combobox', { name: 'Search' });
    fireEvent.focus(input);
    await typeAndWait(input, 'alien');

    const list = screen.getByRole('listbox', { name: 'Search results' });
    expect(within(list).getByRole('group', { name: 'Titles' })).toBeInTheDocument();
    expect(within(list).queryByRole('group', { name: 'Discs & Tapes' })).not.toBeInTheDocument();
    const options = within(list).getAllByRole('option');
    expect(options.map((option) => option.getAttribute('href'))).toEqual([
      '/titles/movie/m1', '/titles/series/s1', '/titles/movie/m1', '/shelves/box/MED0001',
    ]);
    expect(within(list).getByText(/More titles match/)).toBeInTheDocument();
    expect(input).toHaveAttribute('aria-expanded', 'true');
  });

  it('moves with the arrow keys, opens with Enter and closes with Escape', async () => {
    renderSearch();
    const input = screen.getByRole('combobox', { name: 'Search' });
    fireEvent.focus(input);
    await typeAndWait(input, 'alien');

    fireEvent.keyDown(input, { key: 'ArrowDown' });
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    const options = screen.getAllByRole('option');
    expect(options[1]).toHaveAttribute('aria-selected', 'true');
    expect(input).toHaveAttribute('aria-activedescendant', options[1].id);
    fireEvent.keyDown(input, { key: 'ArrowUp' });
    fireEvent.keyDown(input, { key: 'ArrowUp' });
    expect(screen.getAllByRole('option')[3]).toHaveAttribute('aria-selected', 'true'); // wrapped to the last

    fireEvent.keyDown(input, { key: 'Enter' });
    expect(push).toHaveBeenCalledWith('/shelves/box/MED0001');
    expect(input).toHaveValue('');

    await typeAndWait(input, 'alien');
    fireEvent.focus(input);
    expect(screen.getByRole('listbox')).toBeInTheDocument();
    fireEvent.keyDown(input, { key: 'Escape' });
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
    expect(input).toHaveValue('alien');
  });

  it('says when nothing matches and when search fails', async () => {
    searchEverything.mockResolvedValueOnce({ query: 'zz', groups: RESPONSE.groups.map((g) => ({ ...g, items: [], more: false })) });
    renderSearch();
    const input = screen.getByRole('combobox', { name: 'Search' });
    fireEvent.focus(input);
    await typeAndWait(input, 'zz');
    expect(screen.getByText('Nothing matches “zz”.')).toBeInTheDocument();

    searchEverything.mockRejectedValueOnce(new Error('down'));
    await typeAndWait(input, 'zzz');
    expect(screen.getByText(/Search is not available right now/)).toBeInTheDocument();
  });

  it('focuses from / and Ctrl+K, but not while typing elsewhere', () => {
    render(
      <ThemeProvider theme={theme}>
        <input aria-label="Other field" />
        <GlobalSearch />
      </ThemeProvider>,
    );
    const search = screen.getByRole('combobox', { name: 'Search' });
    const other = screen.getByRole('textbox', { name: 'Other field' });

    act(() => other.focus());
    fireEvent.keyDown(other, { key: '/' });
    expect(other).toHaveFocus();

    act(() => { fireEvent.keyDown(other, { key: 'k', ctrlKey: true }); });
    expect(search).toHaveFocus();

    act(() => search.blur());
    act(() => { fireEvent.keyDown(document.body, { key: '/' }); });
    expect(search).toHaveFocus();
  });

  it('opens a full-screen search from a button at phone width', async () => {
    setPhone(true);
    renderSearch();
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    const dialog = screen.getByRole('dialog', { name: 'Search' });
    const input = within(dialog).getByRole('combobox', { name: 'Search' });
    await typeAndWait(input, 'alien');
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(push).toHaveBeenCalledWith('/titles/movie/m1');
  });
});
