/**
 * OMDb and TMDB keys stay on the backend. Next.js inlines every NEXT_PUBLIC_* variable into the
 * browser bundle, so no such variable may name a metadata key, and the web app never calls the
 * OMDb or TMDB API itself: it goes through /api/metadata-search on the backend.
 * Poster and still URLs on TMDB's image CDN (image.tmdb.org) need no key and are fine.
 */
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';

const ROOT = process.cwd();

const sourceFiles = (directory: string): string[] =>
  readdirSync(directory).flatMap((entry) => {
    const full = path.join(directory, entry);
    if (statSync(full).isDirectory()) return sourceFiles(full);
    return /\.(ts|tsx|js|jsx|mjs|cjs)$/.test(entry) ? [full] : [];
  });

/** What the web build reads: its source, its config, and how the image is built. */
const BUILD_FILES = [
  ...sourceFiles(path.join(ROOT, 'src')),
  ...['next.config.mjs', 'Dockerfile', 'docker-compose.yml']
    .map((name) => path.join(ROOT, name))
    .filter((file) => existsSync(file)),
];

const hits = (files: string[], pattern: RegExp): string[] =>
  files
    .flatMap((file) => readFileSync(file, 'utf8').split('\n').map((line, i) => ({ file, line, n: i + 1 })))
    .filter(({ line }) => pattern.test(line))
    .map(({ file, n, line }) => `${path.relative(ROOT, file)}:${n}: ${line.trim()}`);

describe('no metadata key in the web build', () => {
  it('no NEXT_PUBLIC_ variable names an OMDb or TMDB setting', () => {
    expect(hits(BUILD_FILES, /NEXT_PUBLIC_\w*(OMDB|TMDB)/i)).toEqual([]);
  });

  it('the web app never calls the OMDb or TMDB API directly', () => {
    const srcFiles = sourceFiles(path.join(ROOT, 'src'));
    expect(hits(srcFiles, /api\.themoviedb\.org|(?:\/\/|www\.)omdbapi\.com/i)).toEqual([]);
  });

  it('nothing in src/ sends an api_key or apikey parameter', () => {
    const srcFiles = sourceFiles(path.join(ROOT, 'src'));
    expect(hits(srcFiles, /[?&'"]api_?key['"=:]/i)).toEqual([]);
  });
});
