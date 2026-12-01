/**
 * The repository is public: no tracked file may carry a real home-LAN (192.168.x.x) or tailnet
 * (100.64-127.x.x) address. Docs, env templates, scripts and tests use placeholders instead:
 * `<app-host>`, `media-server`, `192.168.1.x`, `100.x.x.x`. An octet written as `x` (or any
 * non-digit) never matches, so documented placeholders pass.
 *
 * Scans every file `git ls-files` lists, skipping lockfiles and binary files. A line that really
 * must keep a matching address goes in ALLOWED as `path:line-text-fragment` with the reason.
 */
import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import path from 'node:path';

const ROOT = process.cwd();

/** An octet: 0-255 written in digits. */
const OCTET = '(?:25[0-5]|2[0-4]\\d|1\\d\\d|[1-9]?\\d)';
/** Not part of a longer number or dotted run (a version string, another address). */
const START = '(?<![\\w.])';
const END = '(?![\\w]|\\.\\d)';

const PATTERNS: Array<[string, RegExp]> = [
  ['a home-LAN address (192.168.x.x)', new RegExp(`${START}192\\.168\\.${OCTET}\\.${OCTET}${END}`)],
  // The CGNAT block tailnets use: first octet 100, second octet 64-127.
  ['a tailnet address (100.64-127.x.x)', new RegExp(`${START}100\\.(?:6[4-9]|[7-9]\\d|1[01]\\d|12[0-7])\\.${OCTET}\\.${OCTET}${END}`)],
];

/**
 * Lines allowed to match, keyed by file path, each with a fragment of the line and the reason.
 * Empty today; add an entry only when a real address is unavoidable, with a comment saying why.
 */
const ALLOWED: Record<string, Array<{ fragment: string; reason: string }>> = {};

const LOCKFILES = /(^|\/)(package-lock\.json|pnpm-lock\.yaml|yarn\.lock|poetry\.lock|uv\.lock|Pipfile\.lock|[^/]+\.lock)$/;
const BINARY_EXTENSIONS =
  /\.(png|jpe?g|gif|webp|ico|bmp|tiff?|pdf|zip|gz|tgz|zst|7z|woff2?|ttf|otf|eot|mp4|mkv|mov|webm|mp3|wav|flac|sqlite|db|bin|exe|dll|so|dylib|pyc)$/i;

const trackedFiles = (): string[] =>
  execFileSync('git', ['ls-files', '-z'], { cwd: ROOT, encoding: 'utf8', maxBuffer: 64 * 1024 * 1024 })
    .split('\0')
    .filter((file) => file && !LOCKFILES.test(file) && !BINARY_EXTENSIONS.test(file));

/** Text content, or null for a binary (NUL byte in the first 8 KB) or a file missing on disk. */
const readText = (file: string): string | null => {
  let buffer: Buffer;
  try {
    buffer = readFileSync(path.join(ROOT, file));
  } catch {
    return null; // deleted in the working tree but still in the index
  }
  if (buffer.subarray(0, 8192).includes(0)) return null;
  return buffer.toString('utf8');
};

const isAllowed = (file: string, line: string) =>
  (ALLOWED[file] ?? []).some(({ fragment }) => line.includes(fragment));

const findHits = (pattern: RegExp, files: string[]): string[] =>
  files.flatMap((file) => {
    const text = readText(file);
    if (text === null) return [];
    return text
      .split('\n')
      .map((line, i) => ({ line, n: i + 1 }))
      .filter(({ line }) => pattern.test(line) && !isAllowed(file, line))
      .map(({ line, n }) => `${file}:${n}: ${line.trim()}`);
  });

/** Builds a sample address at runtime so this file never holds one literally. */
const sample = (...octets: Array<number | string>) => octets.join('.');

describe('no private network addresses in tracked files', () => {
  const files = trackedFiles();

  it('lists tracked files', () => {
    expect(files.length).toBeGreaterThan(100);
  });

  it.each(PATTERNS)('no tracked file holds %s', (_label, pattern) => {
    expect(findHits(pattern, files)).toEqual([]);
  });

  it('the allow-list names files that are tracked', () => {
    for (const file of Object.keys(ALLOWED)) expect(files).toContain(file);
  });

  it('catches real addresses and passes placeholders', () => {
    const [lan, tailnet] = PATTERNS.map(([, pattern]) => pattern);
    expect(lan.test(`http://${sample(192, 168, 123, 45)}:8082`)).toBe(true);
    expect(lan.test(`host ${sample(192, 168, 1, 'x')}`)).toBe(false);
    expect(lan.test(`version ${sample(1, 192, 168, 123, 45)}`)).toBe(false);
    expect(tailnet.test(`ssh -o HostName=${sample(100, 101, 102, 103)}`)).toBe(true);
    expect(tailnet.test(`ssh ${sample(100, 'x', 'x', 'x')}`)).toBe(false);
    // Outside the CGNAT block: ordinary public 100.x addresses are not tailnet ones.
    expect(tailnet.test(sample(100, 63, 1, 1))).toBe(false);
    expect(tailnet.test(sample(100, 128, 1, 1))).toBe(false);
  });
});
