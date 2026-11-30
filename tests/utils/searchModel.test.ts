import { describe, expect, it, vi } from 'vitest';

const get = vi.hoisted(() => vi.fn());
vi.mock('@/service/api/apiClient', () => ({ api: { get } }));

import { searchEverything, type SearchGroup, type SearchResult } from '@/service/search/SearchService';
import {
  flattenSearchGroups,
  LIBRARY_FILES_HREF,
  moveSearchIndex,
  searchResultDetail,
  searchResultHref,
  searchResultKey,
  searchResultLabel,
} from '@/service/search/searchModel';
import { isOverlayOpen, isTypingTarget, shouldIgnoreListShortcut } from '@/utils/keyboard';

const file = (over: Partial<Extract<SearchResult, { kind: 'file' }>> = {}): SearchResult => ({
  kind: 'file', id: 'f1', fileName: 'Alien (1979).mkv', location: 'library', role: 'main',
  seasonNumber: null, episodeNumber: null, missing: false, discId: null, tapeId: null, title: null, ...over,
});

describe('searchEverything', () => {
  it('asks GET /api/search with the query and the per-group limit', async () => {
    get.mockResolvedValue({ query: 'alien', groups: [] });
    await searchEverything('alien & co');
    expect(get).toHaveBeenCalledWith('/api/search?q=alien+%26+co&limit=5');
  });
});

describe('searchResultHref', () => {
  it('opens the existing page for each kind', () => {
    expect(searchResultHref({ kind: 'title', id: 'tt 1', mediaType: 'documentary', title: 'X', year: null }))
      .toBe('/titles/documentary/tt%201');
    expect(searchResultHref({ kind: 'disc', id: 'd1', title: 'X', format: null, storageType: null, storageId: null }))
      .toBe('/discs/discs/d1');
    expect(searchResultHref({ kind: 'tape', id: 't1', title: 'X', tapeLabel: null, tapeType: null, storageType: null, storageId: null }))
      .toBe('/discs/tapes/t1');
    expect(searchResultHref({ kind: 'location', storageType: 'Binder', storageId: 'MED 0002', name: null }))
      .toBe('/shelves/binder/MED%200002');
  });

  it('sends a file to its title, else its disc or tape, the Inbox, or the Library files list', () => {
    expect(searchResultHref(file({ title: { id: 'm1', mediaType: 'movie', title: 'Alien' }, discId: 'd1' })))
      .toBe('/titles/movie/m1');
    expect(searchResultHref(file({ discId: 'd1' }))).toBe('/discs/discs/d1');
    expect(searchResultHref(file({ tapeId: 't1' }))).toBe('/discs/tapes/t1');
    expect(searchResultHref(file({ location: 'ingest' }))).toBe('/inbox');
    expect(searchResultHref(file())).toBe(LIBRARY_FILES_HREF);
  });
});

describe('labels', () => {
  it('names and describes each result', () => {
    const title: SearchResult = { kind: 'title', id: 's1', mediaType: 'series', title: 'Resident Alien', year: '2021–2023' };
    expect(searchResultLabel(title)).toBe('Resident Alien');
    expect(searchResultDetail(title)).toBe('Show · 2021–2023');
    expect(searchResultDetail({ kind: 'disc', id: 'd', title: 'A', format: 'Blu-ray', storageType: 'Box', storageId: 'MED0001' }))
      .toBe('Blu-ray · Box MED0001');
    expect(searchResultDetail({ kind: 'tape', id: 't', title: 'A', tapeLabel: 'VHSC_0001', tapeType: 'vhs_c', storageType: null, storageId: null }))
      .toBe('VHS-C · VHSC_0001');
    const named: SearchResult = { kind: 'location', storageType: 'Box', storageId: 'MED0001', name: 'Sci-fi' };
    expect(searchResultLabel(named)).toBe('Sci-fi');
    expect(searchResultDetail(named)).toBe('Box MED0001');
    const unnamed: SearchResult = { kind: 'location', storageType: 'Box', storageId: 'MED0002', name: null };
    expect(searchResultLabel(unnamed)).toBe('Box MED0002');
    expect(searchResultKey(unnamed)).toBe('location-Box-MED0002');
    expect(searchResultDetail(file({ title: { id: 's', mediaType: 'series', title: 'Show' }, seasonNumber: 1, episodeNumber: 2, missing: true })))
      .toBe('Show · S01E02 · File missing');
    expect(searchResultDetail(file({ location: 'ingest' }))).toBe('In the Inbox');
  });
});

describe('keyboard order', () => {
  it('flattens groups in order and wraps the highlighted index', () => {
    const groups: SearchGroup[] = [
      { kind: 'titles', label: 'Titles', items: [{ kind: 'title', id: 'a', mediaType: 'movie', title: 'A', year: null }], more: false },
      { kind: 'discs', label: 'Discs & Tapes', items: [], more: false },
      { kind: 'files', label: 'Library files', items: [file()], more: false },
    ];
    expect(flattenSearchGroups(groups).map(searchResultKey)).toEqual(['title-a', 'file-f1']);
    expect(moveSearchIndex(-1, 1, 2)).toBe(0);
    expect(moveSearchIndex(-1, -1, 2)).toBe(1);
    expect(moveSearchIndex(1, 1, 2)).toBe(0);
    expect(moveSearchIndex(0, -1, 2)).toBe(1);
    expect(moveSearchIndex(0, 1, 0)).toBe(-1);
  });
});

describe('shortcut guards', () => {
  it('treats inputs, textareas, selects and editable or combobox elements as typing', () => {
    document.body.innerHTML = `
      <input id="i" /><textarea id="t"></textarea><select id="s"></select>
      <div id="e" contenteditable="true"></div><div role="combobox"><span id="c"></span></div><button id="b"></button>`;
    for (const id of ['i', 't', 's', 'c']) expect(isTypingTarget(document.getElementById(id))).toBe(true);
    expect(isTypingTarget(document.getElementById('b'))).toBe(false);
    expect(isTypingTarget(null)).toBe(false);
  });

  it('leaves keys alone with a modifier, while typing, or with a dialog or menu open', () => {
    document.body.innerHTML = '<button id="b"></button><input id="i" />';
    const button = document.getElementById('b')!;
    const keyOn = (target: Element, init: KeyboardEventInit = {}) => {
      const event = new KeyboardEvent('keydown', { key: 'j', bubbles: true, ...init });
      Object.defineProperty(event, 'target', { value: target });
      return event;
    };
    expect(shouldIgnoreListShortcut(keyOn(button))).toBe(false);
    expect(shouldIgnoreListShortcut(keyOn(button, { ctrlKey: true }))).toBe(true);
    expect(shouldIgnoreListShortcut(keyOn(document.getElementById('i')!))).toBe(true);

    const dialog = document.createElement('div');
    dialog.setAttribute('role', 'dialog');
    document.body.appendChild(dialog);
    expect(isOverlayOpen()).toBe(true);
    expect(shouldIgnoreListShortcut(keyOn(button))).toBe(true);
    dialog.remove();
    expect(isOverlayOpen()).toBe(false);
  });
});
