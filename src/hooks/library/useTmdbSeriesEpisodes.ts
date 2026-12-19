import { useEffect, useState } from 'react';

import TmdbService from '@/service/tmdb/TmdbService';
import MediaAssignmentSearchService from '@/service/library/MediaAssignmentSearchService';
import { SeriesEpisodeOption } from '@/service/library/mediaDetailModel';

/** How the series is known: by its TMDB id, its IMDb id, or (last) its title and year. */
export interface SeriesRef {
  tmdbId?: string | number | null;
  imdbId?: string | null;
  title?: string | null;
  year?: number | string | null;
}

type Episodes = SeriesEpisodeOption['episodes'];

// One lookup per series and season for the whole page, however many rows ask.
const seriesIds = new Map<string, Promise<number | null>>();
const seasonLists = new Map<number, Promise<{ seasonNumber: number; seasonTitle: string }[]>>();
const seasonEpisodes = new Map<string, Promise<Episodes>>();

/** For tests: forget every lookup. */
export function clearTmdbSeriesCache(): void {
  seriesIds.clear();
  seasonLists.clear();
  seasonEpisodes.clear();
}

const refKey = (ref: SeriesRef) => `${ref.tmdbId ?? ''}|${ref.imdbId ?? ''}|${ref.title ?? ''}|${ref.year ?? ''}`;

async function findSeriesId(ref: SeriesRef): Promise<number | null> {
  const direct = Number(ref.tmdbId);
  if (ref.tmdbId != null && ref.tmdbId !== '' && Number.isFinite(direct) && direct > 0) return Math.trunc(direct);
  if (ref.imdbId?.trim()) {
    const found = await TmdbService.findTVSeriesByImdbId(ref.imdbId);
    if (found?.id) return Number(found.id);
  }
  if (ref.title?.trim()) {
    // The shared title search, TMDB only; the year picks between shows of the same name.
    const results = await MediaAssignmentSearchService.search(ref.title.trim(), 'series', ['tmdb']);
    const year = Number(ref.year) || null;
    const match = (year && results.find((r) => Number(r.year) === year)) || results[0];
    const id = Number((match?.data as { id?: unknown } | undefined)?.id);
    if (Number.isFinite(id) && id > 0) return id;
  }
  return null;
}

function cached<K, V>(map: Map<K, Promise<V>>, key: K, load: () => Promise<V>): Promise<V> {
  let promise = map.get(key);
  if (!promise) {
    promise = load();
    // A failed lookup may be tried again later.
    promise.catch(() => map.delete(key));
    map.set(key, promise);
  }
  return promise;
}

const loadSeasons = (seriesId: number) =>
  cached(seasonLists, seriesId, async () => {
    const details = await TmdbService.getTVSeriesDetails(seriesId);
    return ((details?.seasons ?? []) as { season_number: number; name?: string }[])
      .filter((s) => s.season_number > 0)
      .map((s) => ({ seasonNumber: s.season_number, seasonTitle: s.name ?? `Season ${s.season_number}` }));
  });

const loadEpisodes = (seriesId: number, season: number) =>
  cached(seasonEpisodes, `${seriesId}:${season}`, async () => {
    const data = await TmdbService.getSeasonDetails(seriesId, season);
    return ((data?.episodes ?? []) as { episode_number: number; name?: string }[]).map((e) => ({
      episodeNumber: e.episode_number,
      title: e.name ?? '',
    }));
  });

export interface TmdbSeriesEpisodes {
  /** 'none': no list could be found, so plain number fields stand in. */
  status: 'idle' | 'loading' | 'ready' | 'none';
  /** The show's seasons; `episodes` is filled for the seasons asked for. */
  seasons: SeriesEpisodeOption[];
  /** Episodes of one season, or null while (or when not) loaded. */
  episodesOf: (season: number | null | undefined) => Episodes | null;
}

/**
 * The seasons and episode names of a show, from TMDB through the backend, as the rip page reads
 * them (TmdbService). `wantSeasons` are the seasons whose episodes are needed now.
 */
export default function useTmdbSeriesEpisodes(ref: SeriesRef | null, wantSeasons: number[] = []): TmdbSeriesEpisodes {
  const key = ref ? refKey(ref) : null;
  const [seriesId, setSeriesId] = useState<number | null>(null);
  const [status, setStatus] = useState<TmdbSeriesEpisodes['status']>('idle');
  const [seasons, setSeasons] = useState<{ seasonNumber: number; seasonTitle: string }[]>([]);
  const [episodes, setEpisodes] = useState<Record<number, Episodes>>({});

  useEffect(() => {
    if (!key || !ref) {
      setStatus('idle');
      return;
    }
    let cancelled = false;
    setStatus('loading');
    cached(seriesIds, key, () => findSeriesId(ref))
      .then(async (id) => {
        if (cancelled) return;
        if (!id) {
          setStatus('none');
          return;
        }
        const list = await loadSeasons(id);
        if (cancelled) return;
        setSeriesId(id);
        setSeasons(list);
        setStatus(list.length ? 'ready' : 'none');
      })
      .catch(() => {
        if (!cancelled) setStatus('none');
      });
    return () => {
      cancelled = true;
    };
    // The ref's fields are all in `key`.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  const wanted = [...new Set(wantSeasons.filter((s) => Number.isInteger(s) && s > 0))].sort((a, b) => a - b).join(',');
  useEffect(() => {
    if (!seriesId || !wanted) return;
    let cancelled = false;
    for (const season of wanted.split(',').map(Number)) {
      loadEpisodes(seriesId, season)
        .then((list) => {
          if (!cancelled) setEpisodes((prev) => (prev[season] === list ? prev : { ...prev, [season]: list }));
        })
        .catch(() => {
          if (!cancelled) setEpisodes((prev) => ({ ...prev, [season]: [] }));
        });
    }
    return () => {
      cancelled = true;
    };
  }, [seriesId, wanted]);

  return {
    status,
    seasons: seasons.map((s) => ({ ...s, episodes: episodes[s.seasonNumber] ?? [] })),
    episodesOf: (season) => (season != null && episodes[season] ? episodes[season] : null),
  };
}
