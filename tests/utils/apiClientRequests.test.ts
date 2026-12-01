/**
 * H1: the one HTTP client (src/service/api/apiClient.ts). Query strings, bodies, response headers,
 * downloads, cancelling, the time limit, and one error type with the status and the backend's
 * `detail`. The 401 redirect itself is covered in apiClientSession.test.ts.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  api,
  ApiError,
  ApiNetworkError,
  ApiTimeoutError,
  discRipperApi,
  isAbortError,
  resetLoginRedirectForTests,
  withQuery,
} from '@/service/api/apiClient';

function jsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  });
}

/** A backend that never answers: the call only settles when its signal aborts. */
function hangingFetch() {
  return vi.fn(
    (_url: string, init?: RequestInit) =>
      new Promise<never>((_resolve, reject) => {
        init?.signal?.addEventListener('abort', () => reject(new DOMException('The operation was aborted.', 'AbortError')));
      }),
  );
}

const lastCall = () => {
  const calls = vi.mocked(fetch).mock.calls;
  const [url, init] = calls[calls.length - 1];
  return { url: String(url), init: init as RequestInit & { headers: Record<string, string> } };
};

let assign: ReturnType<typeof vi.fn>;
const originalLocation = window.location;

beforeEach(() => {
  resetLoginRedirectForTests();
  vi.stubGlobal('fetch', vi.fn());
  assign = vi.fn();
  Object.defineProperty(window, 'location', {
    configurable: true,
    value: { pathname: '/titles', search: '', hash: '', href: 'http://app.test/titles', assign },
  });
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  Object.defineProperty(window, 'location', { configurable: true, value: originalLocation });
});

describe('requests', () => {
  it('prefixes the backend proxy and sends the session cookie', async () => {
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse({ ok: true }));
    await api.get('/api/catalog/movies');
    const { url, init } = lastCall();
    expect(url).toBe('/api/backend/api/catalog/movies');
    expect(init.credentials).toBe('include');
    expect(init.method).toBeUndefined();
  });

  it('prefixes the disc ripper proxy for the ripper client', async () => {
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse([]));
    await discRipperApi.get('/jobs', { query: { status: 'done' } });
    expect(lastCall().url).toBe('/api/disc-ripper/jobs?status=done');
  });

  it('builds query strings, leaving out empty values and repeating arrays', async () => {
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse([]));
    await api.get('/api/things', { query: { q: 'a b', limit: 20, skip: undefined, none: null, id: ['1', '2'] } });
    expect(lastCall().url).toBe('/api/backend/api/things?q=a+b&limit=20&id=1&id=2');
    expect(withQuery('/x?a=1', { b: 2 })).toBe('/x?a=1&b=2');
    expect(withQuery('/x', {})).toBe('/x');
    expect(withQuery('/x', new URLSearchParams({ z: '9' }))).toBe('/x?z=9');
  });

  it.each([
    ['post', 'POST'],
    ['put', 'PUT'],
    ['patch', 'PATCH'],
  ] as const)('%s sends a JSON body', async (method, verb) => {
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse({ saved: true }));
    await expect(api[method]('/api/thing', { a: 1 })).resolves.toEqual({ saved: true });
    const { init } = lastCall();
    expect(init.method).toBe(verb);
    expect(init.body).toBe('{"a":1}');
    expect(init.headers['Content-Type']).toBe('application/json');
  });

  it('delete sends DELETE and reads an empty 204 as undefined', async () => {
    vi.mocked(fetch).mockResolvedValueOnce(new Response(null, { status: 204 }));
    await expect(api.delete('/api/thing/1')).resolves.toBeUndefined();
    expect(lastCall().init.method).toBe('DELETE');
  });

  it('a post without a body sends none', async () => {
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse({}));
    await api.post('/api/thing/1/refresh');
    expect(lastCall().init.body).toBeUndefined();
  });

  it('uploads FormData without a Content-Type, so the browser sets the boundary', async () => {
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse({ name: 'a.jpg' }));
    const form = new FormData();
    form.append('file', new Blob(['x']), 'a.jpg');
    await api.postForm('/api/upload', form);
    const { init } = lastCall();
    expect(init.body).toBe(form);
    expect(init.headers['Content-Type']).toBeUndefined();
  });

  it('downloads a file as a Blob', async () => {
    vi.mocked(fetch).mockResolvedValueOnce(new Response('a,b\n1,2\n', { status: 200, headers: { 'Content-Type': 'text/csv' } }));
    const blob = await api.getBlob('/api/export/movies.csv');
    expect(blob).toBeInstanceOf(Blob);
    expect(blob.size).toBe('a,b\n1,2\n'.length);
    expect(blob.type).toBe('text/csv');
  });

  it('hands back the status and headers when a caller needs them', async () => {
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse([{ id: 1 }], 200, { 'X-Total-Count': '42' }));
    const response = await api.request<Array<{ id: number }>>('/api/catalog/movies', { query: { limit: 1 } });
    expect(response.data).toEqual([{ id: 1 }]);
    expect(response.status).toBe(200);
    expect(response.headers.get('X-Total-Count')).toBe('42');
  });

  it('reads text when asked', async () => {
    vi.mocked(fetch).mockResolvedValueOnce(new Response('plain', { status: 200 }));
    const { data } = await api.request<string>('/api/log', { responseType: 'text' });
    expect(data).toBe('plain');
  });
});

describe('errors', () => {
  it('throws an ApiError with the status, the raw body and the backend detail as message', async () => {
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse({ detail: 'Folder is not empty' }, 409));
    const error = await api.post('/api/files/delete', {}).catch((e) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(409);
    expect(error.body).toBe('{"detail":"Folder is not empty"}');
    expect(error.message).toBe('Folder is not empty');
  });

  it('reads a structured detail ({ code, message })', async () => {
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse({ detail: { code: 'X', message: 'Nope.' } }, 503));
    await expect(api.get('/api/thing')).rejects.toThrow('Nope.');
  });

  it("uses the caller's message when the backend sent no detail", async () => {
    vi.mocked(fetch).mockResolvedValueOnce(new Response('', { status: 500 }));
    await expect(api.post('/api/files/move', {}, { errorMessage: (status) => `Move failed (${status})` })).rejects.toThrow(
      'Move failed (500)',
    );
    vi.mocked(fetch).mockResolvedValueOnce(new Response('busy', { status: 409 }));
    await expect(api.get('/api/thing', { errorMessage: (_status, body) => body })).rejects.toThrow('busy');
    vi.mocked(fetch).mockResolvedValueOnce(new Response('', { status: 500 }));
    await expect(api.get('/api/thing', { errorMessage: 'Failed to load directory' })).rejects.toThrow('Failed to load directory');
  });

  it('falls back to a plain sentence about the status', async () => {
    vi.mocked(fetch).mockResolvedValueOnce(new Response('<html>bad gateway</html>', { status: 502 }));
    await expect(api.get('/api/thing')).rejects.toThrow('The server is not available right now. Try again in a moment.');
  });

  it('a 401 keeps the "API error 401" text and sends the person to sign in', async () => {
    vi.mocked(fetch).mockImplementation(async (input) =>
      String(input).endsWith('/auth/logout') ? jsonResponse({}) : jsonResponse({ detail: 'Not authenticated' }, 401));
    const error = await api.get('/api/files/roots', { errorMessage: 'Failed to load drive roots' }).catch((e) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(401);
    expect(error.message).toMatch(/^API error 401/);
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(assign).toHaveBeenCalledWith(`/login?next=${encodeURIComponent('/titles')}`);
  });

  it('a 401 from the disc ripper proxy also sends the person to sign in', async () => {
    vi.mocked(fetch).mockImplementation(async (input) =>
      String(input).endsWith('/auth/logout') ? jsonResponse({}) : jsonResponse({ detail: 'Not authenticated' }, 401));
    await expect(discRipperApi.get('/jobs')).rejects.toBeInstanceOf(ApiError);
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(assign).toHaveBeenCalledTimes(1);
  });

  it('a request that never reaches a server is an ApiNetworkError', async () => {
    vi.mocked(fetch).mockRejectedValueOnce(new TypeError('Failed to fetch'));
    const error = await api.get('/api/thing').catch((e) => e);
    expect(error).toBeInstanceOf(ApiNetworkError);
    expect(error.message).toBe('Could not reach backend service. Verify Docker services are running.');
  });
});

describe('cancelling and the time limit', () => {
  it('rejects with the AbortError when the caller cancels, not a time-out', async () => {
    vi.stubGlobal('fetch', hangingFetch());
    const controller = new AbortController();
    const pending = api.get('/api/thing', { signal: controller.signal }).catch((e) => e);
    controller.abort();
    const error = await pending;
    expect(isAbortError(error)).toBe(true);
    expect(error).not.toBeInstanceOf(ApiTimeoutError);
  });

  it('does not even start a call whose signal is already aborted', async () => {
    const fetchMock = hangingFetch();
    vi.stubGlobal('fetch', fetchMock);
    const controller = new AbortController();
    controller.abort();
    const error = await api.get('/api/thing', { signal: controller.signal }).catch((e) => e);
    expect(isAbortError(error)).toBe(true);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('gives up after 12 s by default with an ApiTimeoutError', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    const fetchMock = hangingFetch();
    vi.stubGlobal('fetch', fetchMock);
    const pending = api.get('/api/thing').catch((e) => e);
    await vi.advanceTimersByTimeAsync(11_999);
    expect(fetchMock.mock.calls[0][1]?.signal?.aborted).toBe(false);
    await vi.advanceTimersByTimeAsync(1);
    const error = await pending;
    expect(error).toBeInstanceOf(ApiTimeoutError);
    expect(error.message).toBe('Request timed out. Please check that the backend is running and try again.');
  });

  it('takes a time limit per call, also as the older numeric argument', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    vi.stubGlobal('fetch', hangingFetch());
    const viaOptions = api.post('/api/slow', {}, { timeoutMs: 30_000 }).catch((e) => e);
    const viaNumber = api.post('/api/slow', {}, 30_000).catch((e) => e);
    await vi.advanceTimersByTimeAsync(29_999);
    await vi.advanceTimersByTimeAsync(1);
    expect(await viaOptions).toBeInstanceOf(ApiTimeoutError);
    expect(await viaNumber).toBeInstanceOf(ApiTimeoutError);
  });

  it('a time limit of 0 means none, and the ripper client has none by default', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    const fetchMock = hangingFetch();
    vi.stubGlobal('fetch', fetchMock);
    void api.get('/api/slow', { timeoutMs: 0 }).catch(() => undefined);
    void discRipperApi.get('/disc/info').catch(() => undefined);
    await vi.advanceTimersByTimeAsync(10 * 60_000);
    expect(fetchMock.mock.calls.map(([, init]) => init?.signal?.aborted)).toEqual([false, false]);
  });
});
