import React, { useState } from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

// The component calls searchDetailed; it answers with whatever `search` is set to, and no failures.
const searchService = vi.hoisted(() => {
  const service = { search: vi.fn(), lookupImdbId: vi.fn(), searchDetailed: vi.fn() };
  service.searchDetailed.mockImplementation(async (...args: unknown[]) => ({
    results: await service.search(...args),
    failures: [],
  }));
  return service;
});
vi.mock('@/service/library/MediaAssignmentSearchService', () => ({ default: searchService }));

import TitleSearch, { type TitleSearchProps } from '@/components/search/TitleSearch';
import type { SearchResult, TitleMediaType } from '@/service/library/MediaAssignmentSearchService';

const result = (id: string, title: string, extra: Partial<SearchResult> = {}): SearchResult => ({
  id, title, year: '1979', type: 'movie', poster: '', imdbId: id, source: 'omdb', data: {}, ...extra,
});
const ALIEN = result('tt0078748', 'Alien');
const ALIENS = result('tt0090605', 'Aliens', { year: '1986', source: 'catalog' });

/** TitleSearch with its pick and type held the way a caller holds them. */
function Harness({ onPick, initialType = 'movie', ...props }: Partial<TitleSearchProps> & {
  onPick?: (r: SearchResult | null) => void; initialType?: TitleMediaType;
}) {
  const [value, setValue] = useState<SearchResult | null>(null);
  const [mediaType, setMediaType] = useState<TitleMediaType>(initialType);
  return (
    <>
      <TitleSearch
        sources={['catalog', 'omdb']}
        mediaType={mediaType}
        value={value}
        onChange={(r) => { setValue(r); onPick?.(r); }}
        {...props}
        {...(props.onMediaTypeChange ? { onMediaTypeChange: setMediaType } : {})}
      />
      <output data-testid="picked">{value?.title ?? ''}</output>
    </>
  );
}

const input = () => screen.getByRole('combobox', { name: 'Search movie' });

const typeAndSearch = (text: string) => {
  fireEvent.change(input(), { target: { value: text } });
  fireEvent.keyDown(input(), { key: 'Enter' });
};

describe('TitleSearch', () => {
  beforeEach(() => {
    searchService.search.mockReset();
    searchService.lookupImdbId.mockReset();
  });

  it('labels the input, keeps Search disabled until there is a query, and searches the given sources', async () => {
    searchService.search.mockResolvedValue([ALIEN]);
    render(<Harness />);

    expect(screen.getByRole('button', { name: 'Search' })).toBeDisabled();
    fireEvent.change(input(), { target: { value: 'alien' } });
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));

    expect(await screen.findByRole('listbox')).toBeInTheDocument();
    expect(searchService.search).toHaveBeenCalledWith('alien', 'movie', ['catalog', 'omdb']);
    expect(screen.getByRole('option', { name: /Alien/ })).toHaveTextContent('1979 · tt0078748 · OMDb');
  });

  it('shows a loading state while the search runs', async () => {
    let finish: (r: SearchResult[]) => void = () => {};
    searchService.search.mockReturnValue(new Promise((resolve) => { finish = resolve; }));
    render(<Harness />);

    typeAndSearch('alien');
    expect(screen.getByRole('button', { name: 'Searching…' })).toBeDisabled();

    await act(async () => finish([ALIEN]));
    expect(screen.getByRole('button', { name: 'Search' })).toBeEnabled();
  });

  it('says when nothing was found, and shows a failed search', async () => {
    searchService.search.mockResolvedValueOnce([]).mockRejectedValueOnce(new Error('OMDb is down'));
    render(<Harness />);

    typeAndSearch('zzz');
    expect(await screen.findByText('No results found.')).toBeInTheDocument();

    typeAndSearch('alien');
    expect(await screen.findByText('OMDb is down')).toBeInTheDocument();
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
  });

  it('picks with the mouse and marks the pick selected', async () => {
    searchService.search.mockResolvedValue([ALIENS, ALIEN]);
    const onPick = vi.fn();
    render(<Harness onPick={onPick} />);

    typeAndSearch('alien');
    fireEvent.click(await screen.findByRole('option', { name: /^Alien\b(?!s)/ }));

    expect(onPick).toHaveBeenLastCalledWith(ALIEN);
    expect(screen.getByTestId('picked')).toHaveTextContent('Alien');
    expect(screen.getByRole('option', { name: /^Alien\b(?!s)/ })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('option', { name: /Aliens/ })).toHaveAttribute('aria-selected', 'false');
    expect(screen.getByRole('option', { name: /Aliens/ })).toHaveTextContent('In catalog');
  });

  it('moves through the results with the arrow keys and picks with Enter, keeping focus in the input', async () => {
    searchService.search.mockResolvedValue([ALIENS, ALIEN]);
    const onPick = vi.fn();
    render(<Harness onPick={onPick} />);

    typeAndSearch('alien');
    await screen.findByRole('listbox');
    input().focus();

    fireEvent.keyDown(input(), { key: 'ArrowDown' });
    fireEvent.keyDown(input(), { key: 'ArrowDown' });
    const options = screen.getAllByRole('option');
    expect(input()).toHaveAttribute('aria-activedescendant', options[1].id);
    fireEvent.keyDown(input(), { key: 'ArrowUp' });
    expect(input()).toHaveAttribute('aria-activedescendant', options[0].id);

    fireEvent.keyDown(input(), { key: 'Enter' });
    expect(onPick).toHaveBeenLastCalledWith(ALIENS);
    expect(document.activeElement).toBe(input());
    expect(searchService.search).toHaveBeenCalledTimes(1);
  });

  it('drops the pick when a new search starts or the type changes', async () => {
    searchService.search.mockResolvedValue([ALIEN]);
    const onPick = vi.fn();
    render(<Harness onPick={onPick} onMediaTypeChange={() => {}} />);

    typeAndSearch('alien');
    fireEvent.click(await screen.findByRole('option', { name: /Alien/ }));
    expect(screen.getByTestId('picked')).toHaveTextContent('Alien');

    fireEvent.click(screen.getByRole('button', { name: /TV Show/ }));
    expect(onPick).toHaveBeenLastCalledWith(null);
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Search show' })).toBeInTheDocument();
  });

  it('searches as the user types after a pause, keeps the top results, and closes on a pick', async () => {
    searchService.search.mockResolvedValue([ALIEN, ALIENS, result('tt3', 'Alien 3')]);
    const onPick = vi.fn();
    render(<Harness onPick={onPick} searchAsYouType={50} limit={2} closeOnPick sources={['tmdb']} />);

    expect(screen.queryByRole('button', { name: 'Search' })).not.toBeInTheDocument();
    fireEvent.change(input(), { target: { value: 'al' } });
    fireEvent.change(input(), { target: { value: 'alien' } });
    await waitFor(() => expect(screen.getAllByRole('option')).toHaveLength(2));
    expect(searchService.search).toHaveBeenCalledTimes(1);
    expect(searchService.search).toHaveBeenCalledWith('alien', 'movie', ['tmdb']);

    fireEvent.keyDown(input(), { key: 'ArrowDown' });
    fireEvent.keyDown(input(), { key: 'Enter' });
    expect(onPick).toHaveBeenLastCalledWith(ALIEN);
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
    expect(input()).toHaveValue('Alien (1979)');
  });

  it('closes a pick-and-close list with Escape', async () => {
    searchService.search.mockResolvedValue([ALIEN]);
    render(<Harness searchAsYouType={10} closeOnPick />);

    fireEvent.change(input(), { target: { value: 'alien' } });
    await screen.findByRole('listbox');
    fireEvent.keyDown(input(), { key: 'Escape' });
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
  });

  it('looks up an IMDb id and picks the title it names', async () => {
    searchService.lookupImdbId.mockResolvedValue(ALIEN);
    const onPick = vi.fn();
    render(<Harness onPick={onPick} allowImdbId />);

    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Search by' }));
    fireEvent.click(screen.getByRole('option', { name: 'IMDb ID' }));
    const imdb = screen.getByRole('combobox', { name: 'IMDb ID' });
    fireEvent.change(imdb, { target: { value: ' tt0078748 ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Lookup' }));

    await waitFor(() => expect(onPick).toHaveBeenLastCalledWith(ALIEN));
    expect(searchService.lookupImdbId).toHaveBeenCalledWith('tt0078748');
  });

  it('adds the chosen source to the fixed ones', async () => {
    searchService.search.mockResolvedValue([]);
    render(<Harness sources={['catalog']} sourceChoices={['omdb', 'tmdb']} />);

    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Source' }));
    fireEvent.click(screen.getByRole('option', { name: 'TMDB' }));
    typeAndSearch('alien');

    await screen.findByText('No results found.');
    expect(searchService.search).toHaveBeenCalledWith('alien', 'movie', ['catalog', 'tmdb']);
  });

  it('lets the caller draw the results, with a pick helper', async () => {
    searchService.search.mockResolvedValue([ALIEN]);
    const onPick = vi.fn();
    render(
      <Harness
        onPick={onPick}
        renderResults={(found, { pick }) => found.map((r) => (
          <button key={r.id} type="button" onClick={() => pick(r)}>Save {r.title}</button>
        ))}
      />,
    );

    typeAndSearch('alien');
    fireEvent.click(await screen.findByRole('button', { name: 'Save Alien' }));
    expect(onPick).toHaveBeenLastCalledWith(ALIEN);
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
  });

  describe('when a source fails', () => {
    const NO_KEY = 'OMDb API key is not configured on the server.';

    it('shows the reason as an error, not "No results found", when the only source fails', async () => {
      searchService.searchDetailed.mockResolvedValueOnce({ results: [], failures: [{ source: 'omdb', message: NO_KEY }] });
      render(<Harness sources={['omdb']} />);

      typeAndSearch('alien');
      expect(await screen.findByRole('alert')).toHaveTextContent(NO_KEY);
      expect(screen.queryByText('No results found.')).not.toBeInTheDocument();
      expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
    });

    it('lists the results that came back and names the source that failed, with its reason', async () => {
      searchService.searchDetailed.mockResolvedValueOnce({ results: [ALIENS], failures: [{ source: 'omdb', message: NO_KEY }] });
      render(<Harness />);

      typeAndSearch('alien');
      expect(await screen.findByRole('option', { name: /Aliens/ })).toBeInTheDocument();
      const warning = screen.getByText(`OMDb search failed: ${NO_KEY}`);
      expect(warning.closest('[aria-live="polite"]')).not.toBeNull();
      expect(screen.queryByText('No results found.')).not.toBeInTheDocument();
    });

    it('still says "No results found" for a genuine empty answer', async () => {
      searchService.searchDetailed.mockResolvedValueOnce({ results: [], failures: [] });
      render(<Harness />);

      typeAndSearch('zzz');
      expect(await screen.findByText('No results found.')).toBeInTheDocument();
      expect(screen.queryByText(/search failed/)).not.toBeInTheDocument();
    });

    it('names each source when all of several fail', async () => {
      searchService.searchDetailed.mockResolvedValueOnce({
        results: [],
        failures: [{ source: 'catalog', message: 'Backend unavailable' }, { source: 'omdb', message: NO_KEY }],
      });
      render(<Harness />);

      typeAndSearch('alien');
      expect(await screen.findByText(`Catalog search failed: Backend unavailable OMDb search failed: ${NO_KEY}`)).toBeInTheDocument();
    });

    it('shows why an IMDb id lookup failed', async () => {
      searchService.lookupImdbId.mockRejectedValueOnce(new Error(NO_KEY));
      render(<Harness allowImdbId />);

      fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Search by' }));
      fireEvent.click(screen.getByRole('option', { name: 'IMDb ID' }));
      fireEvent.change(screen.getByRole('combobox', { name: 'IMDb ID' }), { target: { value: 'tt0078748' } });
      fireEvent.click(screen.getByRole('button', { name: 'Lookup' }));

      expect(await screen.findByText(NO_KEY)).toBeInTheDocument();
    });

    it('gives a custom rendering the failure too, and still shows it', async () => {
      searchService.searchDetailed.mockResolvedValueOnce({ results: [ALIENS], failures: [{ source: 'tmdb', message: 'TMDB timed out' }] });
      const seen = vi.fn();
      render(
        <Harness
          sources={['catalog', 'tmdb']}
          renderResults={(found, ctx) => { seen(ctx.warnings, ctx.error); return <p>{found.length} posters</p>; }}
        />,
      );

      typeAndSearch('alien');
      expect(await screen.findByText('1 posters')).toBeInTheDocument();
      expect(screen.getByText('TMDB search failed: TMDB timed out')).toBeInTheDocument();
      expect(seen).toHaveBeenLastCalledWith([{ source: 'tmdb', message: 'TMDB timed out' }], null);
    });
  });
});
