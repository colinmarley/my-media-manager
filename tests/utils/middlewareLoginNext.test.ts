// @vitest-environment node
/** W7: the middleware remembers the page when it sends someone to sign in. */
import { describe, expect, it } from 'vitest';
import { NextRequest } from 'next/server';
import { middleware } from '@/middleware';

describe('middleware keeps the page when it sends someone to sign in', () => {
  it('adds ?next= for a page without a session', () => {
    const res = middleware(new NextRequest('http://app.test/discs/sets/1?x=2'));
    const location = new URL(res.headers.get('location') ?? '');
    expect(location.pathname).toBe('/login');
    expect(location.searchParams.get('next')).toBe('/discs/sets/1?x=2');
  });

  it('sends a signed-in visitor of /login?next= straight to that page', () => {
    const res = middleware(new NextRequest('http://app.test/login?next=%2Ftodo', { headers: { cookie: 'session_id=abc' } }));
    expect(new URL(res.headers.get('location') ?? '').pathname).toBe('/todo');
  });

  it('ignores a next that points at another site', () => {
    const res = middleware(new NextRequest('http://app.test/login?next=%2F%2Fevil.test', { headers: { cookie: 'session_id=abc' } }));
    expect(new URL(res.headers.get('location') ?? '').pathname).toBe('/dashboard');
  });
});
