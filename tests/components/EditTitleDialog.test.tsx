import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const service = vi.hoisted(() => ({
  getTitleEdit: vi.fn(),
  saveTitleEdit: vi.fn(),
  lookupMetadata: vi.fn(),
}));

vi.mock('@/service/library/TitleEditService', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/library/TitleEditService')>();
  return { ...actual, ...service };
});

import EditTitleDialog from '@/app/titles/_components/detail/EditTitleDialog';
import { ApiError } from '@/service/api/apiClient';

const info = {
  id: 'm1',
  catalogType: 'movie' as const,
  mediaType: 'movie',
  values: { title: 'Heet', year: 1994, type: 'movie', imdbId: null, tmdbId: null },
  types: ['movie', 'documentary', 'live_performance', 'home_video'],
  lookupAvailable: true,
};

const setup = (overrides: Partial<typeof info> = {}) => {
  service.getTitleEdit.mockResolvedValue({ ...info, ...overrides });
  const onSaved = vi.fn();
  const onClose = vi.fn();
  render(<EditTitleDialog open mediaType="movie" mediaId="m1" onClose={onClose} onSaved={onSaved} />);
  return { onSaved, onClose };
};

const type = (label: string, value: string) =>
  fireEvent.change(screen.getByRole('textbox', { name: new RegExp(`^${label}`) }), { target: { value } });

describe('EditTitleDialog', () => {
  beforeEach(() => {
    service.getTitleEdit.mockReset();
    service.saveTitleEdit.mockReset();
    service.lookupMetadata.mockReset();
  });

  it('starts from the stored values and cannot save until something changes', async () => {
    setup();
    expect(await screen.findByDisplayValue('Heet')).toBeInTheDocument();
    expect(screen.getByDisplayValue('1994')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
  });

  it('sends only the fields that changed', async () => {
    const { onSaved, onClose } = setup();
    await screen.findByDisplayValue('Heet');
    const result = { id: 'm1', catalogType: 'movie', mediaType: 'movie', changed: ['title', 'year'], refreshed: null };
    service.saveTitleEdit.mockResolvedValue(result);

    type('Title', 'Heat ');
    type('Year', '1995');
    expect(screen.getByText(/To-Do lists them under Needs renaming/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(service.saveTitleEdit).toHaveBeenCalledWith('movie', 'm1', { title: 'Heat', year: '1995' }));
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(result));
    expect(onClose).toHaveBeenCalled();
  });

  it('looks a title up by its IMDb ID, fills the form and asks for fresh details on save', async () => {
    setup();
    await screen.findByDisplayValue('Heet');
    service.lookupMetadata.mockResolvedValue({
      found: true, title: 'Heat', year: 1995, imdbId: 'tt0113277', tmdbId: '949', overview: null, sources: ['IMDb', 'TMDB'],
    });
    service.saveTitleEdit.mockResolvedValue({ id: 'm1', catalogType: 'movie', mediaType: 'movie', changed: [], refreshed: { imdb: true, tmdb: true } });

    type('IMDb ID', 'tt0113277');
    fireEvent.click(screen.getByRole('button', { name: 'Look up on IMDb and TMDB' }));

    expect(await screen.findByText('Filled in from IMDb and TMDB: Heat (1995). Check it, then save.')).toBeInTheDocument();
    expect(service.lookupMetadata).toHaveBeenCalledWith({ catalogType: 'movie', imdbId: 'tt0113277' });
    expect(screen.getByDisplayValue('Heat')).toBeInTheDocument();
    expect(screen.getByDisplayValue('949')).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: /Also update the plot, cast and ratings/ })).toBeChecked();

    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() =>
      expect(service.saveTitleEdit).toHaveBeenCalledWith('movie', 'm1', {
        title: 'Heat', year: '1995', imdbId: 'tt0113277', tmdbId: '949', refresh: true,
      }),
    );
  });

  it('searches by title and year when there is no ID, and says when nothing is found', async () => {
    setup();
    await screen.findByDisplayValue('Heet');
    service.lookupMetadata.mockResolvedValue({ found: false, title: null, year: null, imdbId: null, tmdbId: null, overview: null, sources: [] });
    fireEvent.click(screen.getByRole('button', { name: 'Look up on IMDb and TMDB' }));
    expect(await screen.findByText('Nothing was found for this title and year.')).toBeInTheDocument();
    expect(service.lookupMetadata).toHaveBeenCalledWith({ catalogType: 'movie', title: 'Heet', year: '1994' });
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
  });

  it('shows the server\'s message under the input it is about and stays open', async () => {
    const { onSaved, onClose } = setup();
    await screen.findByDisplayValue('Heet');
    service.saveTitleEdit.mockRejectedValue(
      new ApiError(409, JSON.stringify({ detail: { field: 'imdbId', message: 'Ronin already has the IMDb ID tt0122690.' } })),
    );
    type('IMDb ID', 'tt0122690');
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Ronin already has the IMDb ID tt0122690.')).toBeInTheDocument();
    expect(onSaved).not.toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
  });

  it('offers no type and no lookup where they do not apply', async () => {
    setup({ catalogType: 'series' as never, types: ['series'], lookupAvailable: false, values: { ...info.values, type: 'series' } });
    await screen.findByDisplayValue('Heet');
    expect(screen.queryByLabelText('Type')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Look up on IMDb and TMDB' })).toBeDisabled();
    expect(screen.getByText(/no IMDb or TMDB key/)).toBeInTheDocument();
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
  });
});
