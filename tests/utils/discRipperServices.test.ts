import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({ apiGet: vi.fn(), ripperGet: vi.fn(), ripperPost: vi.fn() }));

vi.mock('@/service/api/apiClient', () => ({
  api: { get: mocks.apiGet },
  discRipperApi: { get: mocks.ripperGet, post: mocks.ripperPost },
  DISC_RIPPER_PROXY_BASE: '/api/disc-ripper',
}));

import { findSeasonRips } from '@/service/catalog/DiscCatalogService';
import { DiscRipperService } from '@/service/disc-ripper/DiscRipperService';
import { ApiError } from '@/service/api/apiErrors';

describe('DiscRipperService.getDiscInfo', () => {
  beforeEach(() => {
    mocks.ripperGet.mockReset().mockResolvedValue({ titles: [], error: null });
  });

  it('sends no parameter for an ordinary scan, so any ripper build answers as before', async () => {
    await DiscRipperService.getDiscInfo();
    expect(mocks.ripperGet).toHaveBeenCalledWith('/disc/info', { query: undefined });
  });

  it('asks for a minimum title length when the short titles are wanted', async () => {
    await DiscRipperService.getDiscInfo({ minLengthSeconds: 0 });
    expect(mocks.ripperGet).toHaveBeenCalledWith('/disc/info', { query: { min_length: 0 } });
  });
});

describe('DiscRipperService naming preview', () => {
  const req = {
    disc_type: 'dvd' as const, media_type: 'movie' as const, title: 'Heat', year: 1995, mkv_title_indices: [0],
  };
  const preview = { folder: 'Heat (1995)', season_folder: null, files: [], problems: [] };

  beforeEach(() => {
    mocks.ripperPost.mockReset();
    mocks.ripperGet.mockReset();
  });

  it('asks the ripper, passing the cancel signal on', async () => {
    mocks.ripperPost.mockResolvedValue(preview);
    const signal = new AbortController().signal;
    expect(await DiscRipperService.previewNames(req, signal)).toEqual(preview);
    expect(mocks.ripperPost).toHaveBeenCalledWith('/naming/preview', req, { signal });
  });

  it('is null from a ripper without the endpoint, and throws when the ripper is down', async () => {
    mocks.ripperPost.mockRejectedValueOnce(new ApiError(404, ''));
    expect(await DiscRipperService.previewNames(req)).toBeNull();
    const down = new ApiError(502, 'Disc ripper unreachable');
    mocks.ripperPost.mockRejectedValueOnce(down);
    await expect(DiscRipperService.previewNames(req)).rejects.toBe(down);
  });

  it('passes a cancel through as the abort it is', async () => {
    const abort = new DOMException('The operation was aborted.', 'AbortError');
    mocks.ripperPost.mockRejectedValueOnce(abort);
    await expect(DiscRipperService.previewNames(req, new AbortController().signal)).rejects.toBe(abort);
  });

  it("lists the ripper's extras types, or null when it cannot", async () => {
    const types = [{ value: 'trailer', label: 'Trailer', suffix: 'trailer' }];
    mocks.ripperGet.mockResolvedValueOnce(types);
    expect(await DiscRipperService.getExtrasTypes()).toEqual(types);
    expect(mocks.ripperGet).toHaveBeenCalledWith('/naming/extras-types');
    mocks.ripperGet.mockRejectedValueOnce(new ApiError(404, ''));
    expect(await DiscRipperService.getExtrasTypes()).toBeNull();
  });
});

describe('findSeasonRips', () => {
  const rips = [
    { id: 'a', mediaType: 'show', season: 1, tmdbId: 2316, imdbId: 'tt0386676' },
    { id: 'b', mediaType: 'show', season: 2, tmdbId: 2316, imdbId: 'tt0386676' },
    { id: 'c', mediaType: 'show', season: 1, tmdbId: null, imdbId: 'tt0386676' },
    { id: 'd', mediaType: 'show', season: 1, tmdbId: 999, imdbId: 'tt0000001' },
    { id: 'e', mediaType: 'movie', season: 1, tmdbId: 2316, imdbId: null },
  ];

  beforeEach(() => {
    mocks.apiGet.mockReset().mockImplementation(async (url: string) => {
      if (url.startsWith('/api/rips?')) return rips;
      const id = url.split('/').pop();
      if (id === 'c') throw new Error('gone');
      return { ...rips.find((r) => r.id === id), titles: [{ titleIndex: 0, status: 'delivered', episode: 1 }] };
    });
  });

  it('returns the season\'s rips of the show with their titles', async () => {
    const found = await findSeasonRips({ tmdbId: 2316, imdbId: ' tt0386676 ', season: 1 });
    expect(found.map((r) => r.id)).toEqual(['a']);
    expect(found[0].titles).toHaveLength(1);
    expect(mocks.apiGet).toHaveBeenCalledWith('/api/rips/a');
    expect(mocks.apiGet).toHaveBeenCalledWith('/api/rips/c');
    expect(mocks.apiGet).not.toHaveBeenCalledWith('/api/rips/b');
    expect(mocks.apiGet).not.toHaveBeenCalledWith('/api/rips/d');
    expect(mocks.apiGet).not.toHaveBeenCalledWith('/api/rips/e');
  });

  it('asks nothing without an id to match on, and is empty when the lookup fails', async () => {
    expect(await findSeasonRips({ season: 1 })).toEqual([]);
    expect(mocks.apiGet).not.toHaveBeenCalled();
    mocks.apiGet.mockRejectedValue(new Error('down'));
    expect(await findSeasonRips({ tmdbId: 2316, season: 1 })).toEqual([]);
  });
});
