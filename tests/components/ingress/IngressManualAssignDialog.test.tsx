import { describe, expect, it, vi } from 'vitest';
import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';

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

import IngressManualAssignDialog from '@/app/inbox/_components/ingress/IngressManualAssignDialog';
import type { IngressQueueItem } from '@/service/ingress/IngressAutomationService';
import type { SearchResult } from '@/service/library/MediaAssignmentSearchService';

const target: IngressQueueItem = {
  id: 'ep-1',
  file_path: '/ingest/show.s01e02.mkv',
  file_name: 'show.s01e02.mkv',
  status: 'needs_review',
  attempts: 0,
  queued_at: 0,
  parsed_info: { media_type: 'episode', season: 1, episode: 2 },
};

const result: SearchResult = {
  id: 'tt0903747',
  title: 'Breaking Bad',
  year: '2008',
  type: 'series',
  poster: '',
  imdbId: 'tt0903747',
  source: 'omdb',
  data: {},
};

const otherResult: SearchResult = { ...result, id: 'tt1111111', title: 'The Wire', year: '2002' };

const renderDialog = (overrides: Record<string, unknown> = {}) => {
  const props = {
    open: true,
    assigning: false,
    assignTargetCount: 1,
    assignMediaType: 'movie' as const,
    onAssignMediaTypeChange: vi.fn(),
    selectedAssignResult: null as SearchResult | null,
    onSelectAssignResult: vi.fn(),
    assignTargets: [target] as IngressQueueItem[],
    episodeMapByItemId: { 'ep-1': { season: 1, episode: 2, unknown: false } },
    onEpisodeMappingChange: vi.fn(),
    organizeAfterAssign: true,
    onOrganizeAfterAssignChange: vi.fn(),
    onClose: vi.fn(),
    onAssign: vi.fn(),
    ...overrides,
  };

  render(<IngressManualAssignDialog {...(props as never)} />);

  return props;
};

describe('IngressManualAssignDialog', () => {
  it('states how many queue items the assignment will cover', () => {
    renderDialog({ assignTargetCount: 3 });

    expect(screen.getByText('Manual Assignment')).toBeInTheDocument();
    expect(screen.getByText(/Assigning 3 queue items\./)).toBeInTheDocument();
  });

  it('uses the singular wording for a single queue item', () => {
    renderDialog({ assignTargetCount: 1 });

    expect(screen.getByText(/Assigning 1 queue item\./)).toBeInTheDocument();
  });

  it('keeps Assign disabled until a search result is picked', () => {
    renderDialog();

    expect(screen.getByRole('button', { name: 'Assign' })).toBeDisabled();
  });

  it('assigns the picked result', () => {
    const props = renderDialog({ selectedAssignResult: result });

    const assign = screen.getByRole('button', { name: 'Assign' });
    expect(assign).toBeEnabled();

    fireEvent.click(assign);
    expect(props.onAssign).toHaveBeenCalled();
  });

  const chooseSelect = (label: string, option: string) => {
    fireEvent.mouseDown(screen.getByRole('combobox', { name: label }));
    fireEvent.click(screen.getByRole('option', { name: option }));
  };

  it('looks an IMDb id up when searching by id, and picks the one result', async () => {
    searchService.lookupImdbId.mockResolvedValue(result);
    const props = renderDialog();

    chooseSelect('Search by', 'IMDb ID');
    expect(screen.getByRole('button', { name: 'Lookup' })).toBeDisabled();
    fireEvent.change(screen.getByLabelText('IMDb ID'), { target: { value: 'tt0903747' } });
    fireEvent.keyDown(screen.getByLabelText('IMDb ID'), { key: 'Enter' });

    expect(await screen.findByRole('option', { name: /Breaking Bad/ })).toBeInTheDocument();
    expect(searchService.lookupImdbId).toHaveBeenCalledWith('tt0903747');
    expect(props.onSelectAssignResult).toHaveBeenLastCalledWith(result);
  });

  it('searches the catalog plus the chosen source, for the assignment type', async () => {
    searchService.search.mockResolvedValue([result]);
    const props = renderDialog({ assignMediaType: 'episode' });

    expect(screen.getByRole('button', { name: 'Search' })).toBeDisabled();
    chooseSelect('Source', 'TMDB');
    fireEvent.change(screen.getByLabelText('Search series'), { target: { value: 'breaking' } });
    fireEvent.keyDown(screen.getByLabelText('Search series'), { key: 'Enter' });

    fireEvent.click(await screen.findByRole('option', { name: /Breaking Bad/ }));
    expect(searchService.search).toHaveBeenCalledWith('breaking', 'series', ['catalog', 'tmdb']);
    expect(props.onSelectAssignResult).toHaveBeenLastCalledWith(result);
  });

  it('hides the episode mapping rows for a movie assignment', () => {
    renderDialog({ assignMediaType: 'movie' });

    expect(screen.queryByText('Episode Mapping')).not.toBeInTheDocument();
  });

  it('shows editable season and episode fields for an episode assignment', () => {
    const props = renderDialog({ assignMediaType: 'episode' });

    expect(screen.getByText('Episode Mapping')).toBeInTheDocument();
    expect(screen.getByText('show.s01e02.mkv')).toBeInTheDocument();
    expect(screen.getByLabelText('Season')).toHaveValue(1);
    expect(screen.getByLabelText('Episode')).toHaveValue(2);
    expect(screen.getByRole('checkbox', { name: 'Unknown' })).not.toBeChecked();

    fireEvent.change(screen.getByLabelText('Season'), { target: { value: '3' } });

    expect(props.onEpisodeMappingChange).toHaveBeenCalledWith('ep-1', { season: 3, episode: 2, unknown: false });
  });

  it('takes a through episode for a file that holds more than one', () => {
    const props = renderDialog({
      assignMediaType: 'episode',
      episodeMapByItemId: { 'ep-1': { season: 1, episode: 11, episodeEnd: 12, unknown: false } },
    });

    expect(screen.getByLabelText('Through episode')).toHaveValue(12);

    fireEvent.change(screen.getByLabelText('Through episode'), { target: { value: '13' } });
    expect(props.onEpisodeMappingChange).toHaveBeenLastCalledWith('ep-1', {
      season: 1, episode: 11, episodeEnd: 13, unknown: false,
    });

    fireEvent.change(screen.getByLabelText('Through episode'), { target: { value: '' } });
    expect(props.onEpisodeMappingChange).toHaveBeenLastCalledWith('ep-1', {
      season: 1, episode: 11, episodeEnd: undefined, unknown: false,
    });
  });

  it('leaves the through episode empty for a single episode', () => {
    renderDialog({ assignMediaType: 'episode' });

    expect(screen.getByLabelText('Through episode')).toHaveValue(null);
  });

  it('locks the season and episode fields when the row is marked Unknown', () => {
    const props = renderDialog({
      assignMediaType: 'episode',
      episodeMapByItemId: { 'ep-1': { season: undefined, episode: undefined, unknown: true } },
    });

    expect(screen.getByRole('checkbox', { name: 'Unknown' })).toBeChecked();
    expect(screen.getByLabelText('Season')).toBeDisabled();
    expect(screen.getByLabelText('Episode')).toBeDisabled();

    fireEvent.click(screen.getByRole('checkbox', { name: 'Unknown' }));

    expect(props.onEpisodeMappingChange).toHaveBeenCalledWith('ep-1', {
      season: undefined,
      episode: undefined,
      unknown: false,
    });
  });

  it('shows results ten at a time and says how many there are', async () => {
    searchService.search.mockResolvedValue(
      Array.from({ length: 12 }, (_, n) => ({ ...otherResult, id: `tt${n}`, title: `Wire ${n}` })),
    );
    renderDialog();

    fireEvent.change(screen.getByLabelText('Search movie'), { target: { value: 'wire' } });
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));

    expect(await screen.findByText(/Showing 10 of 12 results/)).toBeInTheDocument();
    expect(screen.getAllByRole('option')).toHaveLength(10);
    fireEvent.click(screen.getByRole('button', { name: 'Show more' }));
    expect(screen.getAllByRole('option')).toHaveLength(12);
  });

  it('lets the operator defer organizing the files', () => {
    const props = renderDialog();

    const organize = screen.getByRole('switch', { name: 'Organize files immediately' });
    expect(organize).toBeChecked();

    fireEvent.click(organize);
    expect(props.onOrganizeAfterAssignChange).toHaveBeenCalledWith(false);
  });

  it('locks the dialog while the assignment request is running', () => {
    renderDialog({ assigning: true, selectedAssignResult: result });

    expect(screen.getByRole('button', { name: 'Assigning…' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeDisabled();
  });

  it('closes through the cancel button', () => {
    const props = renderDialog();

    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));

    expect(props.onClose).toHaveBeenCalled();
  });
});
