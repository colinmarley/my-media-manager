/**
 * OMDb lookups, through the backend (api/metadata_search.py: GET /api/metadata-search/omdb/query).
 * The OMDb key lives only on the server; the backend answers with OMDb's own reply
 * ({ Response: 'True', ... } or { Response: 'False', Error }), so the handling here is unchanged.
 */
import { OmdbResponseFull, OmdbSearchResponse } from '../../types/OmdbResponse.type';
import { api } from '../api/apiClient';

const OMDB_QUERY_PATH = '/api/metadata-search/omdb/query';

const requestOmdb = async (params: URLSearchParams): Promise<any> =>
  api.get<any>(`${OMDB_QUERY_PATH}?${params.toString()}`);

const fetchFromOmdb = async (params: URLSearchParams): Promise<OmdbResponseFull> => {
  const data = await requestOmdb(params);

  if (data?.Response === 'True') {
    return data;
  }

  throw new Error(data?.Error || 'OMDB metadata request failed.');
};

export const retrieveMovieDataByTitle = async (title: string): Promise<OmdbResponseFull> => {
  const params = new URLSearchParams({ t: title, type: 'movie', plot: 'full' });
  return fetchFromOmdb(params);
};

export const retrieveShowDataByTitle = async (title: string): Promise<OmdbResponseFull> => {
  const params = new URLSearchParams({ t: title, type: 'series', plot: 'full' });
  return fetchFromOmdb(params);
};

export const retrieveMediaDataById = async (id: string): Promise<OmdbResponseFull> => {
  const params = new URLSearchParams({ i: id, plot: 'full' });
  return fetchFromOmdb(params);
};

export const searchByText = async (text: string, type?: 'movie' | 'series' | 'episode'): Promise<OmdbSearchResponse[]> => {
  const params = new URLSearchParams({ s: text });
  if (type) params.set('type', type);
  const data = await requestOmdb(params);
  if (data?.Response === 'True') return data.Search;
  return [];
};

export const retrieveEpisodeData = async (seriesId: string, season: number, episode: number): Promise<OmdbResponseFull> => {
  const params = new URLSearchParams({ i: seriesId, season: String(season), episode: String(episode) });
  return fetchFromOmdb(params);
};
