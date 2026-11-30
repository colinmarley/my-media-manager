/** W9: a title added by hand is saved as the type picked, and lands in that list. */
import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn(), post: vi.fn(), delete: vi.fn() }));
vi.mock('@/service/api/apiClient', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/api/apiClient')>();
  return { ...actual, api };
});

import ManualAddTitle from '@/app/titles/_components/ManualAddTitle';
import { getMediaType } from '@/app/titles/_components/libraryHelpers';
import type { CatalogMovie } from '@/types/catalog/Movie.type';

function pickType(label: string) {
  fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Type' }));
  fireEvent.click(within(screen.getByRole('listbox')).getByRole('option', { name: label }));
}

function fillAndAdd(title: string, year: string) {
  fireEvent.change(screen.getByRole('textbox', { name: 'Title' }), { target: { value: title } });
  fireEvent.change(screen.getByRole('textbox', { name: 'Year' }), { target: { value: year } });
  fireEvent.click(screen.getByRole('button', { name: 'Add to Library' }));
}

describe('ManualAddTitle', () => {
  beforeEach(() => {
    Object.values(api).forEach((fn) => fn.mockReset());
    api.get.mockResolvedValue(null); // no title of that name yet
    api.put.mockResolvedValue({});
  });

  it('saves a movie that is not on OMDB or TMDB as a movie, so it shows under Movies', async () => {
    const onAdded = vi.fn();
    render(<ManualAddTitle defaultKind="movie" onAdded={onAdded} />);

    fillAndAdd('A Film Nobody Listed', '1999');

    await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
    const [url, doc] = api.put.mock.calls[0];
    expect(url).toMatch(/^\/api\/catalog\/movies\//);
    expect(doc).toMatchObject({ title: 'A Film Nobody Listed', mediaSubType: 'movie', releaseDate: '01 Jan 1999' });
    expect(getMediaType(doc as CatalogMovie)).toBe('movie');
    // Even if it is later filed in some other folder, the explicit choice wins.
    expect(getMediaType({ ...doc, folderPath: '/library/Live Performances/x' } as CatalogMovie)).toBe('movie');
    expect(onAdded).toHaveBeenCalledWith(doc);
    expect(await screen.findByText('"A Film Nobody Listed" was added to Movies.')).toBeInTheDocument();
  });

  it('saves a show to the series collection', async () => {
    render(<ManualAddTitle defaultKind="movie" onAdded={vi.fn()} />);

    pickType('Show');
    fillAndAdd('Local Cable Show', '1987');

    await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
    const [url, doc] = api.put.mock.calls[0];
    expect(url).toMatch(/^\/api\/catalog\/series\//);
    expect(doc).toMatchObject({ title: 'Local Cable Show', seasons: [], runningDates: '1987' });
    expect(getMediaType(doc as CatalogMovie)).toBe('series');
    expect(await screen.findByText('"Local Cable Show" was added to Shows.')).toBeInTheDocument();
  });

  it('keeps the other kinds: a live performance is still a live performance', async () => {
    render(<ManualAddTitle defaultKind="movie" onAdded={vi.fn()} />);

    pickType('Live performance');
    fillAndAdd('Concert', '2008');

    await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
    const [url, doc] = api.put.mock.calls[0];
    expect(url).toMatch(/^\/api\/catalog\/movies\//);
    expect(getMediaType(doc as CatalogMovie)).toBe('live_performance');
  });

  it('does not save over a title that already exists', async () => {
    api.get.mockResolvedValue({ id: 'existing' });
    const onAdded = vi.fn();
    render(<ManualAddTitle defaultKind="series" onAdded={onAdded} />);

    fillAndAdd('Old Show', '');

    expect(await screen.findByText(/already exists/)).toBeInTheDocument();
    expect(api.put).not.toHaveBeenCalled();
    expect(onAdded).not.toHaveBeenCalled();
  });
});
