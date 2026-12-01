import React from 'react';
import { act, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import OutputNamesPreview, { NAMING_PREVIEW_DEBOUNCE_MS } from '../../src/app/rip/_components/OutputNamesPreview';
import type { NamingPreview, StartJobRequest } from '../../src/types/disc-ripper/DiscRipper.type';
import { ApiError, ApiNetworkError } from '../../src/service/api/apiErrors';

const previewNames = vi.fn();
vi.mock('../../src/service/disc-ripper/DiscRipperService', () => ({
  DiscRipperService: { previewNames: (...args: unknown[]) => previewNames(...args) },
}));

const request = (title: string): StartJobRequest => ({
  disc_type: 'dvd', media_type: 'show', title, year: 2002, season: 1, mkv_title_indices: [0, 1],
  episode_map: { 0: 'S01E01 - Serenity' }, title_content_types: { 1: 'trailer' },
});

const answer = (title: string, problems: string[] = []): NamingPreview => ({
  folder: `${title} (2002)`,
  season_folder: 'Season 01',
  files: [
    { title_index: 0, name: `${title} S01E01 - Serenity.mkv`, content_type: 'episode', is_extra: false },
    { title_index: 1, name: `${title} (2002)-trailer.mkv`, content_type: 'trailer', is_extra: true },
  ],
  problems,
});

/** Lets the debounce run out and the answer arrive. */
async function settle() {
  await act(async () => { vi.advanceTimersByTime(NAMING_PREVIEW_DEBOUNCE_MS); });
  await act(async () => { await Promise.resolve(); });
}

describe('OutputNamesPreview', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    previewNames.mockReset();
  });
  afterEach(() => { vi.useRealTimers(); });

  it('shows nothing until there is something to name', () => {
    render(<OutputNamesPreview request={null} mediaType="show" />);
    expect(screen.queryByText(/the ripper will deliver/)).not.toBeInTheDocument();
    vi.advanceTimersByTime(NAMING_PREVIEW_DEBOUNCE_MS * 2);
    expect(previewNames).not.toHaveBeenCalled();
  });

  it('says it is working, then shows the folder and the names the ripper sent', async () => {
    previewNames.mockResolvedValue(answer('Firefly', ['The title has no characters that can be used in a file name.']));
    render(<OutputNamesPreview request={request('Firefly')} mediaType="show" />);
    expect(screen.getByText('Working out the names…')).toBeInTheDocument();
    await settle();
    expect(previewNames).toHaveBeenCalledWith(request('Firefly'), expect.any(AbortSignal));
    expect(screen.getByText('Firefly (2002)/Season 01/')).toBeInTheDocument();
    expect(screen.getByText('Firefly S01E01 - Serenity.mkv')).toBeInTheDocument();
    expect(screen.getByText('Firefly (2002)-trailer.mkv')).toBeInTheDocument();
    expect(screen.getByText(/no characters that can be used/)).toBeInTheDocument();
    expect(screen.queryByText(/Preview unavailable/)).not.toBeInTheDocument();
  });

  it('asks once after typing stops, and cancels a request the form has moved past', async () => {
    const signals: AbortSignal[] = [];
    let resolveFirst: (p: NamingPreview) => void = () => {};
    previewNames
      .mockImplementationOnce((_req: StartJobRequest, signal: AbortSignal) => {
        signals.push(signal);
        return new Promise((resolve) => { resolveFirst = resolve; });
      })
      .mockImplementation(async (req: StartJobRequest, signal: AbortSignal) => {
        signals.push(signal);
        return answer(req.title);
      });

    const { rerender } = render(<OutputNamesPreview request={request('F')} mediaType="show" />);
    rerender(<OutputNamesPreview request={request('Fi')} mediaType="show" />);
    rerender(<OutputNamesPreview request={request('Fir')} mediaType="show" />);
    await settle();
    expect(previewNames).toHaveBeenCalledTimes(1);
    expect(previewNames.mock.calls[0][0].title).toBe('Fir');

    // The form changes while that answer is still on its way.
    rerender(<OutputNamesPreview request={request('Firefly')} mediaType="show" />);
    expect(signals[0].aborted).toBe(true);
    await settle();
    expect(screen.getByText('Firefly S01E01 - Serenity.mkv')).toBeInTheDocument();

    // The stale answer arriving late changes nothing.
    await act(async () => { resolveFirst(answer('Fir')); await Promise.resolve(); });
    expect(screen.queryByText('Fir S01E01 - Serenity.mkv')).not.toBeInTheDocument();
    expect(screen.getByText('Firefly S01E01 - Serenity.mkv')).toBeInTheDocument();
  });

  it('says the preview is unavailable when the ripper is too old to have it (404)', async () => {
    previewNames.mockResolvedValue(null);
    render(<OutputNamesPreview request={request('Firefly')} mediaType="show" />);
    await settle();
    expect(screen.getByText(/Preview unavailable/)).toBeInTheDocument();
    expect(screen.getByText(/You can still start the rip/)).toBeInTheDocument();
    expect(screen.queryByText(/\.mkv$/)).not.toBeInTheDocument();
  });

  it.each([
    ['no answer at all', () => new ApiNetworkError()],
    ['the proxy says the ripper is down (502)', () => new ApiError(502, 'Disc ripper unreachable')],
  ])('says the preview is unavailable on %s', async (_label, error) => {
    previewNames.mockRejectedValue(error());
    render(<OutputNamesPreview request={request('Firefly')} mediaType="show" />);
    await settle();
    expect(screen.getByText(/Preview unavailable/)).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('shows names again once the ripper answers after being unreachable', async () => {
    previewNames.mockRejectedValueOnce(new Error('down')).mockResolvedValue(answer('Firefly'));
    const { rerender } = render(<OutputNamesPreview request={request('Firefl')} mediaType="show" />);
    await settle();
    expect(screen.getByText(/Preview unavailable/)).toBeInTheDocument();
    rerender(<OutputNamesPreview request={request('Firefly')} mediaType="show" />);
    await settle();
    expect(screen.queryByText(/Preview unavailable/)).not.toBeInTheDocument();
    expect(screen.getByText('Firefly S01E01 - Serenity.mkv')).toBeInTheDocument();
  });
});
