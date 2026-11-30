import { NextResponse } from 'next/server';
import type { NextRequest } from 'next/server';
import { safeNextPath } from '@/service/api/apiClient';

// /api/backend stays public: the backend enforces its own session/bearer auth
// (and the login call itself goes through it). /api/disc-ripper is NOT public:
// the proxy adds the shared RIPPER_SERVICE_TOKEN to every call it makes, so the
// session check here is what stands between a browser and the ripper (and the
// only gate while no token is set). Nothing unauthenticated uses it (the ripper calls the backend
// directly, the mobile app reads rip status via the backend's ripper proxy).
const PUBLIC_PATHS = ['/login', '/_next', '/favicon.ico', '/api/backend'];
const CORRELATION_HEADER = 'X-Correlation-ID';

export function middleware(request: NextRequest) {
  const { pathname } = request.nextUrl;
  const sessionCookie = request.cookies.get('session_id');

  const correlationId = request.headers.get(CORRELATION_HEADER) ?? crypto.randomUUID();
  const requestHeaders = new Headers(request.headers);
  requestHeaders.set(CORRELATION_HEADER, correlationId);
  const forward = { request: { headers: requestHeaders } };

  // Redirect authenticated users away from root and login straight to the dashboard.
  // (Cookie presence doesn't guarantee the session is still valid server-side, but
  // that's handled by the API calls within the dashboard itself.)
  if (sessionCookie && (pathname === '/' || pathname === '/login')) {
    const next = pathname === '/login' ? safeNextPath(request.nextUrl.searchParams.get('next')) : null;
    const response = NextResponse.redirect(new URL(next ?? '/dashboard', request.url));
    response.headers.set(CORRELATION_HEADER, correlationId);
    return response;
  }

  // Static / public paths never need a session.
  if (PUBLIC_PATHS.some((p) => pathname.startsWith(p))) {
    const response = NextResponse.next(forward);
    response.headers.set(CORRELATION_HEADER, correlationId);
    return response;
  }

  // All other paths require a session cookie. API callers get a 401 rather
  // than an HTML redirect to /login.
  if (!sessionCookie && pathname.startsWith('/api/')) {
    const response = NextResponse.json({ detail: 'Not authenticated' }, { status: 401 });
    response.headers.set(CORRELATION_HEADER, correlationId);
    return response;
  }
  if (!sessionCookie) {
    // Remember the page so signing in returns to it (the root is the dashboard anyway).
    const next = pathname === '/' ? null : safeNextPath(`${pathname}${request.nextUrl.search}`);
    const loginUrl = new URL('/login', request.url);
    if (next) loginUrl.searchParams.set('next', next);
    const response = NextResponse.redirect(loginUrl);
    response.headers.set(CORRELATION_HEADER, correlationId);
    return response;
  }

  const response = NextResponse.next(forward);
  response.headers.set(CORRELATION_HEADER, correlationId);
  return response;
}

export const config = {
  matcher: ['/:path*'],
};
