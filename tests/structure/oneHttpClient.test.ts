/**
 * H1: one HTTP client in the web app. Browser code talks to the backend (/api/backend) and the
 * disc ripper (/api/disc-ripper) only through src/service/api/apiClient.ts, so every call gets the
 * same cookies, time limit, error type (ApiError with status and the backend's `detail`) and the
 * same "session ended, go to sign in" handling on a 401.
 *
 * Every browser fetch today goes to one of those two proxies, so the rule is simply: no raw
 * `fetch(` (and no axios / XMLHttpRequest) outside the client module. A call that really cannot use
 * the client goes in ALLOWED with the reason.
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';

const ROOT = process.cwd();
const SRC = path.join(ROOT, 'src');

const sourceFiles = (directory: string): string[] =>
  readdirSync(directory).flatMap((entry) => {
    const full = path.join(directory, entry);
    if (statSync(full).isDirectory()) return sourceFiles(full);
    return /\.(ts|tsx|js|jsx|mjs|cjs)$/.test(entry) ? [full] : [];
  });

const rel = (file: string) => path.relative(ROOT, file).split(path.sep).join('/');

/** Files that may call fetch themselves. */
const ALLOWED: Record<string, string> = {
  // The client itself.
  'src/service/api/apiClient.ts': 'the one HTTP client',
};

/** Server code: the Next route handlers under src/app/api are the proxies the client calls. */
const isServerRoute = (file: string) => rel(file).startsWith('src/app/api/');

const browserFiles = () => sourceFiles(SRC).filter((file) => !isServerRoute(file) && !(rel(file) in ALLOWED));

/** Lines with code only: comments would otherwise trip the patterns. */
const codeLines = (file: string) =>
  readFileSync(file, 'utf8')
    .replace(/\/\*[\s\S]*?\*\//g, (block) => block.replace(/[^\n]/g, ' '))
    .split('\n')
    .map((line, i) => ({ line: line.replace(/(^|[^:])\/\/.*$/, '$1'), n: i + 1 }));

const hits = (files: string[], pattern: RegExp): string[] =>
  files.flatMap((file) =>
    codeLines(file)
      .filter(({ line }) => pattern.test(line))
      .map(({ line, n }) => `${rel(file)}:${n}: ${line.trim()}`),
  );

describe('one HTTP client in the web app', () => {
  it('no raw fetch( outside the client module', () => {
    // `fetch(` and `window.fetch(` / `globalThis.fetch(`, but not `refetch(` or `prefetch(`.
    expect(hits(browserFiles(), /(?<![\w$])(?:(?:window|globalThis|self)\.)?fetch\s*\(/)).toEqual([]);
  });

  it('no second client library (axios) or XMLHttpRequest', () => {
    expect(hits(browserFiles(), /from\s+['"]axios['"]|require\(\s*['"]axios['"]\s*\)|\bXMLHttpRequest\b/)).toEqual([]);
  });

  it('the allow-list names files that exist and still need it', () => {
    for (const file of Object.keys(ALLOWED)) {
      const full = path.join(ROOT, file);
      expect(statSync(full).isFile()).toBe(true);
      expect(hits([full], /(?<![\w$.])fetch\s*\(/).length).toBeGreaterThan(0);
    }
  });

  it('catches the patterns it is meant to catch', () => {
    const pattern = /(?<![\w$])(?:(?:window|globalThis|self)\.)?fetch\s*\(/;
    expect(pattern.test("const res = await fetch('/api/backend/api/files/roots');")).toBe(true);
    expect(pattern.test('window.fetch(url)')).toBe(true);
    expect(pattern.test('void refetch();')).toBe(false);
    expect(pattern.test('router.prefetch(href)')).toBe(false);
  });
});
