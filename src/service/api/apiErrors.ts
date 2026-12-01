/**
 * The errors the web app's HTTP client (./apiClient.ts) throws. They live in their own module so
 * code that tells them apart (`instanceof`) keeps working in tests that mock the client itself.
 */

/** Builds the message for a failed call when the backend sent no `detail`. */
export type ErrorFallback = string | ((status: number, body: string) => string);

/**
 * The text a person sees for a failed call: the backend's `detail` when it sent one, else the
 * caller's `fallback`, else a plain sentence about the status. A 401 keeps the older
 * "API error 401: <body>" text: the sign-in form matches on it, and on a signed-in page a 401
 * sends the person to sign in instead of showing a message.
 */
export function readableApiError(status: number, body: string, fallback?: ErrorFallback): string {
  if (status === 401) return `API error ${status}: ${body}`;
  const detail = apiErrorDetail(body);
  if (detail) return detail;
  if (fallback !== undefined) {
    const text = typeof fallback === 'function' ? fallback(status, body) : fallback;
    if (text) return text;
  }
  if (status === 403) return 'You are not allowed to do that.';
  if (status === 404) return 'Not found. It may have been removed.';
  if (status === 408 || status === 504) return 'The server took too long to answer. Try again.';
  if (status === 502 || status === 503) return 'The server is not available right now. Try again in a moment.';
  if (status >= 500) return `The server had a problem (error ${status}). Try again in a moment.`;
  return `The request did not work (error ${status}).`;
}

/**
 * The backend's own reason in an error body: `detail` as a string, `detail.message`
 * (structured errors), the first `msg` of a FastAPI validation list, or a top-level `message`.
 */
export function apiErrorDetail(body: string): string | null {
  if (!body) return null;
  try {
    const parsed = JSON.parse(body) as { detail?: unknown; message?: unknown };
    if (typeof parsed?.detail === 'string' && parsed.detail.trim()) return parsed.detail.trim();
    const nested = (parsed?.detail as { message?: unknown } | null)?.message;
    if (typeof nested === 'string' && nested.trim()) return nested.trim();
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

  constructor(status: number, body: string, fallback?: ErrorFallback) {
    super(readableApiError(status, body, fallback));
    this.name = 'ApiError';
    this.status = status;
    this.body = body;
  }
}

/** The client's own time limit ran out (a caller's AbortSignal rejects with its AbortError instead). */
export class ApiTimeoutError extends Error {
  constructor(message = 'Request timed out. Please check that the backend is running and try again.') {
    super(message);
    this.name = 'ApiTimeoutError';
  }
}

/** No answer at all: the request never reached a server (fetch itself failed). */
export class ApiNetworkError extends Error {
  constructor(message = 'Could not reach backend service. Verify Docker services are running.') {
    super(message);
    this.name = 'ApiNetworkError';
  }
}

/** The HTTP status of a failed api call, also for errors from before ApiError existed. */
export function apiErrorStatus(error: unknown): number | null {
  if (error instanceof ApiError) return error.status;
  const match = error instanceof Error ? /^API error (\d{3})/.exec(error.message) : null;
  return match ? Number(match[1]) : null;
}

/** True for the AbortError a caller's own AbortSignal causes (not the client's time limit). */
export function isAbortError(error: unknown): boolean {
  return (error as { name?: unknown } | null)?.name === 'AbortError';
}
