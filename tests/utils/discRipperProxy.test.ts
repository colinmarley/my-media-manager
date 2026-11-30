// @vitest-environment node
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { NextRequest } from 'next/server';
import { GET, POST } from '@/app/api/disc-ripper/[...path]/route';
import { middleware } from '@/middleware';

const fetchMock = vi.fn();

beforeEach(() => {
  vi.stubGlobal('fetch', fetchMock);
  vi.stubEnv('DISC_RIPPER_URL', 'http://ripper.test:8083');
});

afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe('/api/disc-ripper proxy', () => {
  it('targets the runtime DISC_RIPPER_URL', async () => {
    fetchMock.mockResolvedValue(new Response('[]', { headers: { 'content-type': 'application/json' } }));
    const res = await GET(new NextRequest('http://app.test/api/disc-ripper/jobs?status=failed'));
    expect(res.status).toBe(200);
    expect(fetchMock.mock.calls[0][0]).toBe('http://ripper.test:8083/jobs?status=failed');
  });

  it('streams the SSE job log without buffering and marks it no-transform', async () => {
    let push!: (s: string) => void;
    const upstreamBody = new ReadableStream<Uint8Array>({
      start(controller) {
        push = (s) => controller.enqueue(new TextEncoder().encode(s));
      },
    });
    fetchMock.mockResolvedValue(new Response(upstreamBody, {
      headers: { 'content-type': 'text/event-stream', 'content-encoding': 'gzip', 'content-length': '99' },
    }));

    const res = await GET(new NextRequest('http://app.test/api/disc-ripper/jobs/j1/log'));
    expect(fetchMock.mock.calls[0][0]).toBe('http://ripper.test:8083/jobs/j1/log');
    expect(res.headers.get('content-type')).toBe('text/event-stream');
    expect(res.headers.get('cache-control')).toBe('no-cache, no-transform');
    expect(res.headers.get('content-encoding')).toBeNull();
    expect(res.headers.get('content-length')).toBeNull();

    // The first event is readable while the upstream stream is still open.
    const reader = res.body!.getReader();
    push('data: line one\n\n');
    const { value } = await reader.read();
    expect(new TextDecoder().decode(value)).toBe('data: line one\n\n');
    await reader.cancel();
  });

  it('forwards a JSON POST body', async () => {
    fetchMock.mockResolvedValue(new Response('{"id":"j2"}', { headers: { 'content-type': 'application/json' } }));
    const res = await POST(new NextRequest('http://app.test/api/disc-ripper/jobs/start', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ titles: [1] }),
    }));
    expect(res.status).toBe(200);
    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect(init.method).toBe('POST');
    expect(new TextDecoder().decode(init.body as ArrayBuffer)).toBe('{"titles":[1]}');
  });

  it('returns 502 when the ripper is unreachable', async () => {
    fetchMock.mockRejectedValue(new Error('ECONNREFUSED'));
    const res = await GET(new NextRequest('http://app.test/api/disc-ripper/disc/info'));
    expect(res.status).toBe(502);
  });
});

describe('/api/disc-ripper proxy: RIPPER_SERVICE_TOKEN', () => {
  const TOKEN = 'test-service-token';
  const json = () => new Response('[]', { headers: { 'content-type': 'application/json' } });
  const sentHeaders = (call = 0) => new Headers((fetchMock.mock.calls[call][1] as RequestInit | undefined)?.headers);

  it('sends the token as a bearer when set', async () => {
    vi.stubEnv('RIPPER_SERVICE_TOKEN', TOKEN);
    fetchMock.mockResolvedValue(json());
    await GET(new NextRequest('http://app.test/api/disc-ripper/jobs'));
    expect(sentHeaders().get('authorization')).toBe(`Bearer ${TOKEN}`);
  });

  it('sends no authorization when unset or empty', async () => {
    vi.stubEnv('RIPPER_SERVICE_TOKEN', '');
    fetchMock.mockResolvedValue(json());
    await GET(new NextRequest('http://app.test/api/disc-ripper/jobs'));
    expect(sentHeaders().get('authorization')).toBeNull();
  });

  it('drops a client authorization header, with or without a token', async () => {
    fetchMock.mockImplementation(async () => json());
    const fromBrowser = () => new NextRequest('http://app.test/api/disc-ripper/jobs/start', {
      method: 'POST',
      headers: { authorization: 'Bearer from-the-browser', 'content-type': 'application/json' },
      body: '{}',
    });

    vi.stubEnv('RIPPER_SERVICE_TOKEN', '');
    await POST(fromBrowser());
    expect(sentHeaders(0).get('authorization')).toBeNull();
    expect(sentHeaders(0).get('content-type')).toBe('application/json');

    vi.stubEnv('RIPPER_SERVICE_TOKEN', TOKEN);
    await POST(fromBrowser());
    expect(sentHeaders(1).get('authorization')).toBe(`Bearer ${TOKEN}`);
  });

  it('reads the token per request, not at module load', async () => {
    fetchMock.mockImplementation(async () => json());
    vi.stubEnv('RIPPER_SERVICE_TOKEN', 'first');
    await GET(new NextRequest('http://app.test/api/disc-ripper/jobs'));
    vi.stubEnv('RIPPER_SERVICE_TOKEN', 'second');
    await GET(new NextRequest('http://app.test/api/disc-ripper/jobs'));
    expect(sentHeaders(0).get('authorization')).toBe('Bearer first');
    expect(sentHeaders(1).get('authorization')).toBe('Bearer second');
  });

  it('never returns the token to the browser', async () => {
    vi.stubEnv('RIPPER_SERVICE_TOKEN', TOKEN);
    fetchMock.mockResolvedValue(new Response('[]', {
      headers: { 'content-type': 'application/json', authorization: `Bearer ${TOKEN}` },
    }));
    const res = await GET(new NextRequest('http://app.test/api/disc-ripper/jobs'));
    expect(res.headers.get('authorization')).toBeNull();
    res.headers.forEach((value) => expect(value).not.toContain(TOKEN));
  });

  it('sends the token on the preview stream fetch', async () => {
    vi.stubEnv('RIPPER_SERVICE_TOKEN', TOKEN);
    fetchMock.mockResolvedValue(new Response('nope', { status: 404 }));
    const res = await GET(new NextRequest('http://app.test/api/disc-ripper/jobs/j1/files/0/stream'));
    expect(res.status).toBe(404);
    expect(sentHeaders().get('authorization')).toBe(`Bearer ${TOKEN}`);
  });

  it('sends the token on the duration probe fetch', async () => {
    vi.stubEnv('RIPPER_SERVICE_TOKEN', TOKEN);
    fetchMock.mockResolvedValue(new Response('nope', { status: 404 }));
    const res = await GET(new NextRequest('http://app.test/api/disc-ripper/jobs/j1/files/0/metadata'));
    expect(res.status).toBe(404);
    expect(sentHeaders().get('authorization')).toBe(`Bearer ${TOKEN}`);
  });
});

describe('middleware session gate for /api/disc-ripper', () => {
  it('rejects requests without a session cookie with 401', () => {
    const res = middleware(new NextRequest('http://app.test/api/disc-ripper/jobs'));
    expect(res.status).toBe(401);
  });

  it('lets requests with a session cookie through', () => {
    const res = middleware(new NextRequest('http://app.test/api/disc-ripper/jobs', {
      headers: { cookie: 'session_id=abc' },
    }));
    expect(res.status).toBe(200);
  });

  it('keeps /api/backend public (the backend does its own auth)', () => {
    const res = middleware(new NextRequest('http://app.test/api/backend/auth/login'));
    expect(res.status).toBe(200);
  });
});
