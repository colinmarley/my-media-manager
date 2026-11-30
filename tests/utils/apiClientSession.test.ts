/**
 * W7: an expired session sends the person to sign in (once, remembering the page), and other
 * failures read as sentences instead of "API error 500".
 */
import { vi, describe, it, expect, beforeEach, afterEach } from 'vitest';
import {
  api,
  ApiError,
  apiErrorStatus,
  readableApiError,
  resetLoginRedirectForTests,
  safeNextPath,
} from '@/service/api/apiClient';

function jsonResponse(body: unknown, status: number): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

let assign: ReturnType<typeof vi.fn>;
const originalLocation = window.location;

function setLocation(href: string) {
  const url = new URL(href);
  assign = vi.fn();
  Object.defineProperty(window, 'location', {
    configurable: true,
    value: { pathname: url.pathname, search: url.search, hash: url.hash, href: url.href, assign },
  });
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

describe('apiClient on a 401', () => {
  beforeEach(() => {
    resetLoginRedirectForTests();
    vi.stubGlobal('fetch', vi.fn());
    setLocation('http://app.test/titles/movie/abc?tab=files');
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    Object.defineProperty(window, 'location', { configurable: true, value: originalLocation });
  });

  it('clears the stale cookie and goes to sign in, remembering the page', async () => {
    vi.mocked(fetch).mockImplementation(async (input) =>
      String(input).endsWith('/auth/logout') ? jsonResponse({}, 200) : jsonResponse({ detail: 'Not authenticated' }, 401));

    await expect(api.get('/api/catalog/movies')).rejects.toBeInstanceOf(ApiError);
    await flush();

    expect(vi.mocked(fetch).mock.calls.map(([url]) => String(url))).toContain('/api/backend/auth/logout');
    expect(assign).toHaveBeenCalledTimes(1);
    expect(assign).toHaveBeenCalledWith(`/login?next=${encodeURIComponent('/titles/movie/abc?tab=files')}`);
  });

  it('redirects once when several requests fail together', async () => {
    vi.mocked(fetch).mockImplementation(async (input) =>
      String(input).endsWith('/auth/logout') ? jsonResponse({}, 200) : jsonResponse({ detail: 'x' }, 401));

    await Promise.allSettled([1, 2, 3, 4, 5, 6].map((n) => api.get(`/api/thing/${n}`)));
    await flush();

    expect(assign).toHaveBeenCalledTimes(1);
    expect(vi.mocked(fetch).mock.calls.filter(([url]) => String(url).endsWith('/auth/logout'))).toHaveLength(1);
  });

  it('does not redirect for the "am I signed in" check or the login call', async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ detail: 'Not authenticated' }, 401));

    await expect(api.get('/auth/me')).rejects.toThrow('API error 401');
    await expect(api.post('/auth/login', { password: 'wrong' })).rejects.toThrow('API error 401');
    await flush();

    expect(assign).not.toHaveBeenCalled();
  });

  it('does not redirect while already on the sign-in page', async () => {
    setLocation('http://app.test/login?next=%2Ftitles');
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ detail: 'x' }, 401));

    await expect(api.get('/api/catalog/movies')).rejects.toThrow();
    await flush();

    expect(assign).not.toHaveBeenCalled();
  });

  it('does not redirect on other statuses', async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ detail: 'boom' }, 500));

    await expect(api.get('/api/catalog/movies')).rejects.toThrow('boom');
    await flush();

    expect(assign).not.toHaveBeenCalled();
  });
});

describe('readable error messages', () => {
  it('uses the backend detail when it is a string', () => {
    expect(readableApiError(409, '{"detail":"That title already exists."}')).toBe('That title already exists.');
    expect(readableApiError(400, '{"detail":{"code":"X","message":"Pick a season."}}')).toBe('Pick a season.');
  });

  it('falls back to a sentence instead of "API error 500"', () => {
    expect(readableApiError(500, 'Internal Server Error')).toMatch(/server had a problem/i);
    expect(readableApiError(500, '')).not.toMatch(/API error/);
    expect(readableApiError(404, '<html>nope</html>')).toMatch(/not found/i);
    expect(readableApiError(503, '')).toMatch(/not available/i);
  });

  it('keeps the status on the error for callers that branch on it', () => {
    const error = new ApiError(503, '{"detail":"Ripper down"}');
    expect(error.message).toBe('Ripper down');
    expect(apiErrorStatus(error)).toBe(503);
    expect(error.body).toBe('{"detail":"Ripper down"}');
  });
});

describe('safeNextPath', () => {
  it('allows a path on this site', () => {
    expect(safeNextPath('/titles/movie/a?tab=files')).toBe('/titles/movie/a?tab=files');
  });

  it('rejects other sites, odd schemes and the sign-in page', () => {
    for (const bad of ['https://evil.test/', '//evil.test', '/\\evil.test', 'javascript:alert(1)', '/login', '/login?next=/x', '', null]) {
      expect(safeNextPath(bad)).toBeNull();
    }
  });
});
