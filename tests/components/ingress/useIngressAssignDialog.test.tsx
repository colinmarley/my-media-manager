import { act, renderHook } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import useIngressAssignDialog from '@/hooks/ingress/useIngressAssignDialog';
import type { IngressQueueItem } from '@/service/ingress/IngressAutomationService';
import type { SearchResult } from '@/service/library/MediaAssignmentSearchService';

const item: IngressQueueItem = {
  id: 'q1', file_path: '/ingest/a.mkv', file_name: 'a.mkv', status: 'needs_review',
  attempts: 0, queued_at: 0, parsed_info: { media_type: 'movie' },
};

const setup = () => renderHook(() => useIngressAssignDialog({
  queueItems: [item], refreshAll: vi.fn(), setError: vi.fn(), setSelectedQueueItemIds: vi.fn(),
}));

describe('useIngressAssignDialog pick', () => {
  it('an IMDb id for an episode switches to an episode assignment with its season and episode', () => {
    const { result } = setup();
    act(() => result.current.openAssignDialog(['q1']));
    expect(result.current.assignMediaType).toBe('movie');

    const episode: SearchResult = {
      id: 'tt01', title: 'Pilot', year: '2008', type: 'series', poster: '', imdbId: 'tt01', source: 'omdb',
      data: { Type: 'episode', Season: '1', Episode: '2' },
    };
    act(() => result.current.setSelectedAssignResult(episode));

    expect(result.current.selectedAssignResult).toBe(episode);
    expect(result.current.assignMediaType).toBe('episode');
    expect(result.current.episodeMapByItemId.q1).toEqual({ season: 1, episode: 2, unknown: false });
  });

  it('a movie pick leaves the type and mapping alone', () => {
    const { result } = setup();
    act(() => result.current.openAssignDialog(['q1']));
    const before = result.current.episodeMapByItemId;
    act(() => result.current.setSelectedAssignResult({
      id: 'tt02', title: 'Alien', year: '1979', type: 'movie', poster: '', imdbId: 'tt02', source: 'omdb', data: { Type: 'movie' },
    }));
    expect(result.current.assignMediaType).toBe('movie');
    expect(result.current.episodeMapByItemId).toEqual(before);
  });
});
