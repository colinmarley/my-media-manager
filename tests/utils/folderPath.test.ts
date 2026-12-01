import { describe, expect, it } from 'vitest';
import { parentPath, pathCrumbs } from '@/utils/folderPath';

describe('parentPath', () => {
  it('walks POSIX paths up to the root, then to the drive list', () => {
    expect(parentPath('/media/ingest')).toBe('/media');
    expect(parentPath('/media/ingest/')).toBe('/media');
    expect(parentPath('/media')).toBe('/');
    expect(parentPath('/')).toBe('');
    expect(parentPath('')).toBe('');
  });

  it('walks Windows paths up to the drive, then to the drive list', () => {
    expect(parentPath('C:\\Media\\Movies')).toBe('C:\\Media');
    expect(parentPath('C:\\Media')).toBe('C:\\');
    expect(parentPath('C:\\')).toBe('');
  });
});

describe('pathCrumbs', () => {
  it('names each folder from the root down', () => {
    expect(pathCrumbs('/media/ingest')).toEqual([
      { name: '/', path: '/' },
      { name: 'media', path: '/media' },
      { name: 'ingest', path: '/media/ingest' },
    ]);
    expect(pathCrumbs('C:\\Media')).toEqual([
      { name: 'C:', path: 'C:\\' },
      { name: 'Media', path: 'C:\\Media' },
    ]);
    expect(pathCrumbs('')).toEqual([]);
  });
});
