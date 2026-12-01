/**
 * H2: one title search and one folder picker. A new screen that searches OMDb or TMDB for a title
 * uses TitleSearch (src/components/search) or MediaAssignmentSearchService.search; one that picks a
 * folder on the server uses FolderPickerDialog / FolderPathField (src/components/files/FolderPicker).
 *
 * The cheap, reliable signal of a one-off is the raw call it would need, so this pins each raw
 * call to the one module that makes it.
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';

const ROOT = process.cwd();
const SRC = path.join(ROOT, 'src');

const sourceFiles = (directory: string): string[] =>
  readdirSync(directory).flatMap((entry) => {
    const full = path.join(directory, entry);
    if (statSync(full).isDirectory()) return sourceFiles(full);
    return /\.(ts|tsx)$/.test(entry) ? [full] : [];
  });

const rel = (file: string) => path.relative(ROOT, file).split(path.sep).join('/');

const codeOf = (file: string) =>
  readFileSync(file, 'utf8')
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/(^|[^:])\/\/.*$/gm, '$1');

const filesMatching = (pattern: RegExp) => sourceFiles(SRC).filter((file) => pattern.test(codeOf(file))).map(rel);

describe('one title search and one folder picker', () => {
  it('only the shared search calls the OMDb and TMDB title searches', () => {
    expect(filesMatching(/\bsearchByText\s*\(/)).toEqual(['src/service/library/MediaAssignmentSearchService.ts']);
    expect(filesMatching(/\.search(Movies|TV)\s*\(/)).toEqual(['src/service/library/MediaAssignmentSearchService.ts']);
  });

  it('only the folder browse service lists drive roots and subfolders', () => {
    expect(filesMatching(/['"`]\/api\/files\/(browse|roots)['"`]/)).toEqual(['src/service/files/FolderBrowseService.ts']);
  });

  it('only the library folder helpers browse the library folder', () => {
    expect(filesMatching(/['"`]\/api\/files\/dest-folder\/browse['"`]/)).toEqual(['src/service/library/mediaFolderFiles.ts']);
  });
});
