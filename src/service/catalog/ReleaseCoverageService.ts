/**
 * What each box set, case or disc should give you, what is linked, and the
 * library files that probably came from it. Backed by
 * GET /api/catalog/coverage?per_release=true, GET /releases/{id}/file-suggestions
 * and POST /releases/{id}/link-files (backend/api/releases.py).
 */
import { api } from '../api/apiClient';

export type ReleaseState = 'complete' | 'partial' | 'none' | 'skipped';
export type Packaging = 'case' | 'box_set' | 'combo_pack' | 'loose' | null;

/** One title (or season, or episode range) a release holds. */
export interface ReleaseTarget {
  mediaType: 'movie' | 'series';
  mediaId: string;
  title: string | null;
  seasonNumber: number | null;
  episodeStart: number | null;
  episodeEnd: number | null;
}

export interface TargetProgress extends ReleaseTarget {
  /** Distinct movies / episodes linked to the release. */
  have: number;
  /** null when the episode count is not known. */
  expected: number | null;
  satisfied: boolean;
}

export interface CoverageContent extends TargetProgress {
  /** expected - have, or null when expected is not known. */
  missing: number | null;
}

export interface ReleaseCoverage {
  id: string;
  title: string;
  edition: string | null;
  packaging: Packaging;
  expectedDiscCount: number | null;
  state: ReleaseState;
  discCount: number;
  unrippedDiscCount: number;
  skippedDiscCount: number;
  incompleteSet: boolean;
  linkedFileCount: number;
  /** Countable gaps, added up over contents. */
  missing: number;
  /** Series in it whose episode count is not known. */
  unknownTargets: number;
  /** Unlinked library files that could be from it, and how many are ticked by default. */
  candidates: number;
  preselected: number;
  contents: CoverageContent[];
}

export interface CoverageSummary {
  releases: { total: number; complete: number; partial: number; none: number; skipped: number; loose: number; incompleteSets: number };
  perRelease: ReleaseCoverage[];
}

export type FileFit = 'fits' | 'mismatch' | 'unknown';

export interface SuggestedFile {
  id: string;
  fileName: string;
  relativePath: string | null;
  fileSize: number | null;
  role: 'main' | 'version' | 'episode' | string;
  seasonNumber: number | null;
  episodeNumber: number | null;
  episodeEndNumber: number | null;
  width: number | null;
  height: number | null;
  resolutionCategory: string | null;
  fit: FileFit;
  preselected: boolean;
}

export interface SuggestionGroup extends TargetProgress {
  files: SuggestedFile[];
}

export interface FileSuggestions {
  releaseId: string;
  state: ReleaseState;
  formats: string[];
  groups: SuggestionGroup[];
}

export interface LinkResult {
  releaseId: string;
  discId: string | null;
  linked: string[];
}

export function getReleaseCoverage(): Promise<CoverageSummary> {
  return api.get<CoverageSummary>('/api/catalog/coverage?per_release=true');
}

export function getFileSuggestions(releaseId: string): Promise<FileSuggestions> {
  return api.get<FileSuggestions>(`/api/catalog/releases/${encodeURIComponent(releaseId)}/file-suggestions`);
}

export function linkFilesToRelease(releaseId: string, fileIds: string[], discId?: string | null): Promise<LinkResult> {
  const body: { fileIds: string[]; discId?: string } = { fileIds };
  if (discId) body.discId = discId;
  return api.post<LinkResult>(`/api/catalog/releases/${encodeURIComponent(releaseId)}/link-files`, body);
}

// ---------------------------------------------------------------------------
// Wording and ordering
// ---------------------------------------------------------------------------

/** Linking more files than this at once asks first. */
export const CONFIRM_LINK_OVER = 5;

export function packagingLabel(packaging: Packaging | undefined): string {
  switch (packaging) {
    case 'box_set': return 'Box set';
    case 'combo_pack': return 'Combo pack';
    case 'case': return 'Case';
    case 'loose': return 'Single disc';
    default: return '';
  }
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** "Seinfeld, season 3", "Seinfeld, season 3, episodes 7-12", "Alien". */
export function targetLabel(t: ReleaseTarget): string {
  const name = t.title || (t.mediaType === 'movie' ? 'Unknown movie' : 'Unknown show');
  if (t.mediaType === 'movie') return name;
  if (t.seasonNumber == null) return `${name}, all seasons`;
  let label = `${name}, season ${t.seasonNumber}`;
  if (t.episodeStart != null && t.episodeEnd != null) label += `, episodes ${t.episodeStart}-${t.episodeEnd}`;
  else if (t.episodeStart != null) label += `, from episode ${t.episodeStart}`;
  else if (t.episodeEnd != null) label += `, up to episode ${t.episodeEnd}`;
  return label;
}

/** "18 of 22 episodes", "Linked", "Not linked yet", "3 episodes (total not known)". */
export function progressLabel(p: TargetProgress): string {
  if (p.mediaType === 'movie') return p.have ? 'Linked' : 'Not linked yet';
  if (p.expected) return `${p.have} of ${plural(p.expected, 'episode')}`;
  return `${plural(p.have, 'episode')} (total not known)`;
}

/** The one line for a release: "Should give you 22 episodes, you have 18." */
export function releaseSummary(r: ReleaseCoverage): string {
  if (r.state === 'skipped') return 'Every disc is marked as not to be ripped.';
  if (r.contents.length === 0) {
    return r.linkedFileCount
      ? `${plural(r.linkedFileCount, 'file')} linked. It does not say what is on it.`
      : 'It does not say what is on it, so no files can be matched yet.';
  }
  const counted = r.contents.filter((c) => c.expected);
  const expected = counted.reduce((sum, c) => sum + (c.expected ?? 0), 0);
  const have = counted.reduce((sum, c) => sum + Math.min(c.have, c.expected ?? 0), 0);
  const allMovies = r.contents.every((c) => c.mediaType === 'movie');
  const unit = allMovies ? 'movie' : counted.every((c) => c.mediaType === 'series') ? 'episode' : 'item';
  let line = counted.length
    ? `Should give you ${plural(expected, unit)}, you have ${have}.`
    : '';
  if (r.unknownTargets) {
    line += `${line ? ' ' : ''}${plural(r.unknownTargets, 'show')} without a known episode count.`;
  }
  return line;
}

/** Something to do: files are missing or nothing is linked. Skipped and complete ones are not. */
export function isIncomplete(r: ReleaseCoverage): boolean {
  return r.state === 'partial' || r.state === 'none';
}

const STATE_RANK: Record<ReleaseState, number> = { none: 0, partial: 1, complete: 2, skipped: 3 };

/** Worst gaps first: most missing, then nothing linked before partly linked, then by title. */
export function sortByGap(rows: ReleaseCoverage[]): ReleaseCoverage[] {
  return [...rows].sort((a, b) => {
    const ia = isIncomplete(a) ? 0 : 1;
    const ib = isIncomplete(b) ? 0 : 1;
    if (ia !== ib) return ia - ib;
    if (a.missing !== b.missing) return b.missing - a.missing;
    if (STATE_RANK[a.state] !== STATE_RANK[b.state]) return STATE_RANK[a.state] - STATE_RANK[b.state];
    if (a.unknownTargets !== b.unknownTargets) return b.unknownTargets - a.unknownTargets;
    return (a.title || '').localeCompare(b.title || '', undefined, { sensitivity: 'base' });
  });
}

export function stateLabel(state: ReleaseState): string {
  switch (state) {
    case 'complete': return 'Complete';
    case 'partial': return 'Some missing';
    case 'none': return 'Nothing linked';
    case 'skipped': return 'Not ripping';
    default: return state;
  }
}

/** What a suggested file is: "S03E04", "S03E04-E05", "Main file", "Another version". */
export function fileKind(f: SuggestedFile): string {
  if (f.role === 'episode' && f.seasonNumber != null && f.episodeNumber != null) {
    const pad = (n: number) => String(n).padStart(2, '0');
    const end = f.episodeEndNumber && f.episodeEndNumber !== f.episodeNumber ? `-E${pad(f.episodeEndNumber)}` : '';
    return `S${pad(f.seasonNumber)}E${pad(f.episodeNumber)}${end}`;
  }
  if (f.role === 'main') return 'Main file';
  if (f.role === 'version') return 'Another version';
  return 'Episode';
}

/** Why a file was suggested, in one sentence. */
export function suggestionReason(f: SuggestedFile, group: ReleaseTarget, formats: string[]): string {
  const what = group.mediaType === 'movie'
    ? `It is ${f.role === 'version' ? 'a version' : 'the main file'} of ${group.title || 'this movie'}`
    : `It is an episode of ${targetLabel(group)}`;
  const discs = formats.length ? formats.join(' / ') : 'the discs';
  const size = f.width && f.height ? `${f.width}x${f.height}` : null;
  let fit = '';
  if (f.fit === 'fits') fit = `; ${size ?? 'its picture size'} matches ${discs}`;
  else if (f.fit === 'mismatch') fit = `; but ${size ?? 'its picture size'} does not match ${discs}`;
  else fit = formats.length ? '; its picture size is not known' : '';
  return `${what} and is not linked to any disc${fit}.`;
}
