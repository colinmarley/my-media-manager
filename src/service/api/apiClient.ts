// Use the Next.js API proxy so cookies are set on the same origin as the frontend.
// /api/backend/* → backend server (avoids cross-origin cookie issues)
const API_BASE = '/api/backend';

/** The sign-in page, and the backend's own sign-in calls (/auth/me, /auth/login, ...). */
export const LOGIN_PATH = '/login';
const AUTH_API_PREFIX = '/auth/';

/**
 * The text a person sees for a failed call: the backend's `detail` when it is a string,
 * else a plain sentence about the status. A 401 keeps the older "API error 401: <body>"
 * text: the sign-in form matches on it, and on a signed-in page a 401 sends the person to
 * sign in instead of showing a message.
 */
export function readableApiError(status: number, body: string): string {
  if (status === 401) return `API error ${status}: ${body}`;
  const detail = detailOf(body);
  if (detail) return detail;
  if (status === 403) return 'You are not allowed to do that.';
  if (status === 404) return 'Not found. It may have been removed.';
  if (status === 408 || status === 504) return 'The server took too long to answer. Try again.';
  if (status === 502 || status === 503) return 'The server is not available right now. Try again in a moment.';
  if (status >= 500) return `The server had a problem (error ${status}). Try again in a moment.`;
  return `The request did not work (error ${status}).`;
}

function detailOf(body: string): string | null {
  if (!body) return null;
  try {
    const parsed = JSON.parse(body) as { detail?: unknown; message?: unknown };
    if (typeof parsed?.detail === 'string' && parsed.detail.trim()) return parsed.detail.trim();
    // Structured errors: { detail: { code, message } }.
    const nested = (parsed?.detail as { message?: unknown } | null)?.message;
    if (typeof nested === 'string' && nested.trim()) return nested.trim();
    // FastAPI validation errors: a list of { msg }.
    if (Array.isArray(parsed?.detail)) {
      const first = parsed.detail.find((d) => typeof d?.msg === 'string');
      if (first) return String(first.msg);
    }
    if (typeof parsed?.message === 'string' && parsed.message.trim()) return parsed.message.trim();
  } catch {
    // Not JSON: fall back to the status sentence rather than show raw HTML or text.
  }
  return null;
}

/**
 * A non-2xx response. `status` and `body` let callers branch without parsing the message;
 * the message is the readable text from `readableApiError`.
 */
export class ApiError extends Error {
  readonly status: number;
  readonly body: string;

  constructor(status: number, body: string) {
    super(readableApiError(status, body));
    this.name = 'ApiError';
    this.status = status;
    this.body = body;
  }
}

/** The HTTP status of a failed api call, also for errors from before ApiError existed. */
export function apiErrorStatus(error: unknown): number | null {
  if (error instanceof ApiError) return error.status;
  const match = error instanceof Error ? /^API error (\d{3})/.exec(error.message) : null;
  return match ? Number(match[1]) : null;
}

/**
 * Where sign-in may send someone back to: a path on this site only (no "//host", no
 * "/\host", no scheme), and never the sign-in page itself.
 */
export function safeNextPath(next: string | null | undefined): string | null {
  if (!next || !next.startsWith('/') || next.startsWith('//') || next.startsWith('/\\')) return null;
  if (/[\u0000-\u001f]/.test(next)) return null;
  const path = next.split(/[?#]/)[0];
  if (path === LOGIN_PATH || path.startsWith(`${LOGIN_PATH}/`)) return null;
  return next;
}

let redirectingToLogin = false;

/** For tests: forget that a redirect to sign in already started. */
export function resetLoginRedirectForTests(): void {
  redirectingToLogin = false;
}

/**
 * The session ended: clear the stale cookie (the middleware would otherwise bounce
 * /login back to the dashboard) and go to sign in, remembering the page. Runs once per
 * page load however many calls fail together, never on the sign-in page itself, and
 * never for the backend's own /auth calls (the "am I signed in" check, the login form,
 * changing the passphrase), which handle a 401 themselves.
 */
function sendToLogin(apiPath: string): void {
  if (typeof window === 'undefined' || redirectingToLogin) return;
  if (apiPath.startsWith(AUTH_API_PREFIX)) return;
  const { pathname, search, hash } = window.location;
  if (pathname === LOGIN_PATH || pathname.startsWith(`${LOGIN_PATH}/`)) return;
  redirectingToLogin = true;
  const next = safeNextPath(`${pathname}${search}${hash}`);
  const target = next ? `${LOGIN_PATH}?next=${encodeURIComponent(next)}` : LOGIN_PATH;
  const go = () => window.location.assign(target);
  fetch(`${API_BASE}/auth/logout`, { method: 'POST', credentials: 'include' }).then(go, go);
}

async function apiFetch<T>(path: string, options: RequestInit = {}, timeoutMs = 12000): Promise<T> {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), timeoutMs);

  try {
    const res = await fetch(`${API_BASE}${path}`, {
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...options.headers },
      signal: controller.signal,
      ...options,
    });

    if (!res.ok) {
      let body = '';
      try {
        body = await res.text();
      } catch {
        body = '';
      }
      if (res.status === 401) sendToLogin(path);
      throw new ApiError(res.status, body);
    }

    return res.json() as Promise<T>;
  } catch (err: any) {
    if (err?.name === 'AbortError') {
      throw new Error('Request timed out. Please check that the backend is running and try again.');
    }
    if (err instanceof TypeError) {
      throw new Error('Could not reach backend service. Verify Docker services are running.');
    }
    throw err;
  } finally {
    clearTimeout(timeout);
  }
}

export const api = {
  get:    <T>(path: string)                => apiFetch<T>(path),
  post:   <T>(path: string, body: unknown, timeoutMs?: number) =>
    apiFetch<T>(path, { method: 'POST', body: JSON.stringify(body) }, timeoutMs),
  put:    <T>(path: string, body: unknown) => apiFetch<T>(path, { method: 'PUT',    body: JSON.stringify(body) }),
  patch:  <T>(path: string, body: unknown) => apiFetch<T>(path, { method: 'PATCH',  body: JSON.stringify(body) }),
  delete: <T>(path: string)               => apiFetch<T>(path, { method: 'DELETE' }),
  // Multipart upload: empty headers so the browser sets the multipart boundary.
  postForm: <T>(path: string, body: FormData, timeoutMs?: number) =>
    apiFetch<T>(path, { method: 'POST', body, headers: {} }, timeoutMs),
};
