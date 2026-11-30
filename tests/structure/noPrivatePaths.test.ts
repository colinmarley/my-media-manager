/**
 * The repository is public: the web app must not carry a real library path or a LAN address.
 * Folders come from the server's settings; placeholders use neutral examples.
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';

const SRC = path.join(process.cwd(), 'src');

const sourceFiles = (directory: string): string[] =>
  readdirSync(directory).flatMap((entry) => {
    const full = path.join(directory, entry);
    if (statSync(full).isDirectory()) return sourceFiles(full);
    return /\.(ts|tsx|js|mjs)$/.test(entry) ? [full] : [];
  });

const FORBIDDEN: Array<[string, RegExp]> = [
  ['the media share path', /\/ark\//],
  ['a private LAN address', /\b(?:192\.168|10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b/],
];

describe('no private paths in src/', () => {
  it.each(FORBIDDEN)('no file holds %s', (_label, pattern) => {
    const hits = sourceFiles(SRC)
      .flatMap((file) => readFileSync(file, 'utf8').split('\n').map((line, i) => ({ file, line, n: i + 1 })))
      .filter(({ line }) => pattern.test(line))
      .map(({ file, n, line }) => `${path.relative(process.cwd(), file)}:${n}: ${line.trim()}`);
    expect(hits).toEqual([]);
  });
});
