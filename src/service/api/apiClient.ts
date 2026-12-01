/**
 * The web app's one HTTP client. Every browser call to the backend (through the Next proxy at
 * /api/backend) or to the disc ripper (through /api/disc-ripper) goes through here, so every
 * call gets the same cookies, time limit, error type and signed-out handling.
 * tests/structure/oneHttpClient.test.ts keeps raw `fetch` to those proxies out of the rest of src/.
 */
import {
  ApiError,
  ApiNetworkError,
  ApiTimeoutError,
  type ErrorFallback,
} from './apiErrors';

export {
  ApiError,
  ApiNetworkError,
  ApiTimeoutError,
  apiErrorDetail,
  apiErrorStatus,
  isAbortError,
  readableApiError,
} from './apiErrors';
export type { ErrorFallback } from './apiErrors';

// Use the Next.js API proxy so cookies are set on the same origin as the frontend.
// /api/backend/* → backend server (avoids cross-origin cookie issues)
const API_BASE = '/api/backend';
/** Same-origin proxy (src/app/api/disc-ripper) in front of the disc ripper. */
export const DISC_RIPPER_PROXY_BASE = '/api/disc-ripper';

/** The sign-in page, and the backend's own sign-in calls (/auth/me, /auth/login, ...). */
export const LOGIN_PATH = '/login';
const AUTH_API_PREFIX = `${API_BASE}/auth/`;

const DEFAULT_TIMEOUT_MS = 12000;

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
function sendToLogin(url: string): void {
  if (typeof window === 'undefined' || redirectingToLogin) return;
  if (url.startsWith(AUTH_API_PREFIX)) return;
  const { pathname, search, hash } = window.location;
  if (pathname === LOGIN_PATH || pathname.startsWith(`${LOGIN_PATH}/`)) return;
  redirectingToLogin = true;
  const next = safeNextPath(`${pathname}${search}${hash}`);
  const target = next ? `${LOGIN_PATH}?next=${encodeURIComponent(next)}` : LOGIN_PATH;
  const go = () => window.location.assign(target);
  fetch(`${API_BASE}/auth/logout`, { method: 'POST', credentials: 'include' }).then(go, go);
}

type QueryValue = string | number | boolean | null | undefined;
/** Query parameters: `null`/`undefined` are left out, an array repeats the key. */
export type Query = URLSearchParams | Record<string, QueryValue | readonly QueryValue[]>;

export interface RequestOptions {
  query?: Query;
  /** Cancels the call; it then rejects with the signal's AbortError (see `isAbortError`). */
  signal?: AbortSignal;
  /** Time limit in ms; 0 means none. Defaults to the client's (12 s for the backend). */
  timeoutMs?: number;
  headers?: Record<string, string>;
  /** The message when the server sends no `detail` (see `readableApiError`). */
  errorMessage?: ErrorFallback;
}

export type ResponseType = 'json' | 'text' | 'blob' | 'none';

export interface FullRequest extends RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  /** Sent as JSON. */
  json?: unknown;
  /** Sent as multipart; the browser sets the boundary. */
  form?: FormData;
  /** How to read a successful answer. Defaults to JSON (an empty body reads as undefined). */
  responseType?: ResponseType;
}

/** A successful answer with its status and headers, for callers that need e.g. X-Total-Count. */
export interface ApiResponse<T> {
  data: T;
  status: number;
  headers: Headers;
}

interface ClientConfig {
  base: string;
  timeoutMs: number;
  timeoutMessage?: string;
  networkMessage?: string;
}

export function withQuery(path: string, query?: Query): string {
  if (!query) return path;
  const params = query instanceof URLSearchParams ? new URLSearchParams(query) : new URLSearchParams();
  if (!(query instanceof URLSearchParams)) {
    for (const [key, value] of Object.entries(query)) {
      const values = Array.isArray(value) ? value : [value];
      for (const v of values) if (v !== null && v !== undefined) params.append(key, String(v));
    }
  }
  const text = params.toString();
  if (!text) return path;
  return `${path}${path.includes('?') ? '&' : '?'}${text}`;
}

async function readBody(res: Response, type: ResponseType): Promise<unknown> {
  if (type === 'none') return undefined;
  if (type === 'blob') return res.blob();
  if (type === 'text') return res.text();
  if (res.status === 204) return undefined;
  return res.json();
}

/** The third argument of the shorthand methods: options, or (older callers) a time limit. */
type OptionsArg = RequestOptions | number | undefined;
const toOptions = (arg: OptionsArg): RequestOptions => (typeof arg === 'number' ? { timeoutMs: arg } : arg ?? {});

function createClient(config: ClientConfig) {
  async function request<T = unknown>(path: string, req: FullRequest = {}): Promise<ApiResponse<T>> {
    const url = withQuery(`${config.base}${path}`, req.query);
    const timeoutMs = req.timeoutMs ?? config.timeoutMs;
    // Cancelled before it started: reject as fetch would, without sending anything.
    if (req.signal?.aborted) throw req.signal.reason ?? new DOMException('The operation was aborted.', 'AbortError');

    // One signal for both the caller's cancel and the time limit, so each can be told apart.
    const controller = new AbortController();
    let timedOut = false;
    const timer = timeoutMs > 0 ? setTimeout(() => { timedOut = true; controller.abort(); }, timeoutMs) : null;
    const onCallerAbort = () => controller.abort(req.signal?.reason);
    req.signal?.addEventListener('abort', onCallerAbort);

    const headers: Record<string, string> = req.form ? { ...req.headers } : { 'Content-Type': 'application/json', ...req.headers };
    const init: RequestInit = { credentials: 'include', headers, signal: controller.signal };
    if (req.method && req.method !== 'GET') init.method = req.method;
    if (req.form) init.body = req.form;
    else if (req.json !== undefined) init.body = JSON.stringify(req.json);

    try {
      let res: Response;
      try {
        res = await fetch(url, init);
      } catch (err) {
        if (timedOut) throw new ApiTimeoutError(config.timeoutMessage);
        if ((err as { name?: unknown })?.name === 'AbortError') throw err;
        if (err instanceof TypeError) throw new ApiNetworkError(config.networkMessage);
        throw err;
      }

      if (!res.ok) {
        let body = '';
        try {
          body = await res.text();
        } catch {
          body = '';
        }
        if (res.status === 401) sendToLogin(url);
        throw new ApiError(res.status, body ?? '', req.errorMessage);
      }

      try {
        const data = (await readBody(res, req.responseType ?? 'json')) as T;
        return { data, status: res.status, headers: res.headers };
      } catch (err) {
        if (timedOut) throw new ApiTimeoutError(config.timeoutMessage);
        throw err;
      }
    } finally {
      if (timer) clearTimeout(timer);
      req.signal?.removeEventListener('abort', onCallerAbort);
    }
  }

  const data = async <T>(path: string, req: FullRequest): Promise<T> => (await request<T>(path, req)).data;

  return {
    /** The full form: any method, body, response type, with the answer's status and headers. */
    request,
    get: <T>(path: string, options?: RequestOptions) => data<T>(path, { ...options }),
    post: <T>(path: string, body?: unknown, options?: OptionsArg) =>
      data<T>(path, { ...toOptions(options), method: 'POST', json: body }),
    put: <T>(path: string, body?: unknown, options?: OptionsArg) =>
      data<T>(path, { ...toOptions(options), method: 'PUT', json: body }),
    patch: <T>(path: string, body?: unknown, options?: OptionsArg) =>
      data<T>(path, { ...toOptions(options), method: 'PATCH', json: body }),
    delete: <T>(path: string, options?: RequestOptions) => data<T>(path, { ...options, method: 'DELETE' }),
    /** Multipart upload: no Content-Type header, so the browser sets the multipart boundary. */
    postForm: <T>(path: string, body: FormData, options?: OptionsArg) =>
      data<T>(path, { ...toOptions(options), method: 'POST', form: body }),
    /** A file download (CSV, image, ...) as a Blob. */
    getBlob: (path: string, options?: RequestOptions) => data<Blob>(path, { ...options, responseType: 'blob' }),
  };
}

export type ApiClient = ReturnType<typeof createClient>;

/** The backend, through /api/backend. Paths start with /api/... or /auth/... */
export const api: ApiClient = createClient({ base: API_BASE, timeoutMs: DEFAULT_TIMEOUT_MS });

/**
 * The disc ripper, through /api/disc-ripper. No default time limit: a scan or a job start can
 * take as long as the drive needs (callers set one where they want it).
 */
export const discRipperApi: ApiClient = createClient({
  base: DISC_RIPPER_PROXY_BASE,
  timeoutMs: 0,
  timeoutMessage: 'The disc ripper took too long to answer.',
  networkMessage: 'Could not reach the disc ripper.',
});
