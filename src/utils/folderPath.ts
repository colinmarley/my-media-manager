/**
 * Path arithmetic for the folder picker, for POSIX paths (/media/ingest) and Windows ones
 * (C:\Media). The empty path is the list of drive roots, above every root.
 */

const DRIVE = /^[A-Za-z]:$/;

const separatorOf = (path: string) => (path.includes('\\') || DRIVE.test(path.slice(0, 2)) ? '\\' : '/');

const stripTrailing = (path: string) => (path === '/' ? path : path.replace(/[\\/]+$/, ''));

/** The folder above `path`; '' (the drive roots) above a root such as / or C:\. */
export function parentPath(path: string): string {
  const trimmed = stripTrailing(path.trim());
  if (!trimmed || trimmed === '/' || DRIVE.test(trimmed)) return '';
  const index = trimmed.lastIndexOf(separatorOf(trimmed));
  if (index < 0) return '';
  if (index === 0) return '/';
  const parent = trimmed.slice(0, index);
  return DRIVE.test(parent) ? `${parent}\\` : parent;
}

/** Each folder from the root down to `path`, for a breadcrumb. */
export function pathCrumbs(path: string): Array<{ name: string; path: string }> {
  const crumbs: Array<{ name: string; path: string }> = [];
  let current = path.trim();
  while (current && crumbs.length < 256) {
    const trimmed = stripTrailing(current);
    const name = trimmed === '/' ? '/' : DRIVE.test(trimmed) ? trimmed : trimmed.slice(trimmed.lastIndexOf(separatorOf(trimmed)) + 1);
    crumbs.unshift({ name, path: current });
    current = parentPath(current);
  }
  return crumbs;
}
