import React, { useState } from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }));
vi.mock('@/service/api/apiClient', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/service/api/apiClient')>()),
  api,
}));

import { FolderPathField, FolderPickerDialog } from '@/components/files/FolderPicker';

const dir = (path: string) => ({ name: path.split('/').filter(Boolean).pop() ?? '/', path, isDirectory: true, size: 0 });
const TREE: Record<string, ReturnType<typeof dir>[]> = {
  '/': [dir('/media'), dir('/srv')],
  '/media': [dir('/media/ingest'), { name: 'notes.txt', path: '/media/notes.txt', isDirectory: false, size: 3 }],
  '/media/ingest': [],
};

beforeEach(() => {
  api.get.mockReset().mockResolvedValue({ data: [dir('/')] });
  api.post.mockReset().mockImplementation(async (_url: string, body: { path: string }) => {
    if (body.path === '/broken') throw new Error('Permission denied');
    return { data: TREE[body.path] ?? [] };
  });
});

const folders = () => within(screen.getByRole('list', { name: /Drives|Subfolders/ })).getAllByRole('button');

describe('FolderPickerDialog', () => {
  it('starts at the drive roots, opens folders, lists only folders and picks the current one', async () => {
    const onSelect = vi.fn();
    const onClose = vi.fn();
    render(<FolderPickerDialog open onClose={onClose} onSelect={onSelect} />);

    expect(screen.getByRole('button', { name: 'Use This Folder' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Up' })).toBeDisabled();
    expect(api.get).toHaveBeenCalledWith('/api/files/roots', expect.anything());

    fireEvent.click(await screen.findByRole('button', { name: /^\/\s*\// }));
    fireEvent.click(await screen.findByRole('button', { name: /media/ }));
    expect(await screen.findByRole('button', { name: /ingest/ })).toBeInTheDocument();
    expect(screen.queryByText('notes.txt')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Folder path')).toHaveValue('/media');

    fireEvent.click(screen.getByRole('button', { name: 'Use This Folder' }));
    expect(onSelect).toHaveBeenCalledWith('/media');
    expect(onClose).toHaveBeenCalled();
  });

  it('goes up, follows the breadcrumb and shows an empty folder', async () => {
    render(<FolderPickerDialog open onClose={vi.fn()} onSelect={vi.fn()} initialPath="/media/ingest" />);

    expect(await screen.findByText('No subfolders here. You can still use this folder.')).toBeInTheDocument();
    const crumbs = screen.getByRole('navigation', { name: 'Current folder' });
    expect(within(crumbs).getByRole('button', { name: 'ingest' })).toHaveAttribute('aria-current', 'location');

    fireEvent.click(screen.getByRole('button', { name: 'Up' }));
    expect(await screen.findByRole('button', { name: /ingest/ })).toBeInTheDocument();
    expect(screen.getByLabelText('Folder path')).toHaveValue('/media');

    fireEvent.click(within(crumbs).getByRole('button', { name: /Drives/ }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Up' })).toBeDisabled());
  });

  it('goes to a typed path on Enter, and shows a folder that cannot be read with a retry', async () => {
    render(<FolderPickerDialog open onClose={vi.fn()} onSelect={vi.fn()} />);
    await screen.findByRole('list', { name: 'Drives' });

    expect(screen.getByRole('button', { name: 'Go' })).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Folder path'), { target: { value: '/broken' } });
    fireEvent.keyDown(screen.getByLabelText('Folder path'), { key: 'Enter' });

    expect(await screen.findByText('Permission denied')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(2));
  });

  it('shows the loading state, then moves focus to the first folder after browsing from the list', async () => {
    let release: () => void = () => {};
    api.post.mockImplementationOnce(() => new Promise((resolve) => { release = () => resolve({ data: TREE['/'] }); }));
    render(<FolderPickerDialog open onClose={vi.fn()} onSelect={vi.fn()} />);

    const root = await screen.findByRole('button', { name: /^\/\s*\// });
    root.focus();
    fireEvent.click(root);
    expect(screen.getByLabelText('Loading folders')).toBeInTheDocument();

    await act(async () => release());
    await waitFor(() => expect(document.activeElement).toBe(folders()[0]));
    expect(folders()[0]).toHaveTextContent('media');
  });
});

describe('FolderPathField', () => {
  function Field({ start = '' }: { start?: string }) {
    const [value, setValue] = useState(start);
    return <FolderPathField label="Ingest Folder" value={value} onChange={setValue} browseFrom="/" />;
  }

  it('types a path, or browses from the typed one and fills it in', async () => {
    render(<Field start="/media" />);
    expect(screen.getByLabelText('Ingest Folder')).toHaveValue('/media');

    fireEvent.click(screen.getByRole('button', { name: 'Browse for Ingest Folder' }));
    fireEvent.click(await screen.findByRole('button', { name: /ingest/ }));
    await screen.findByText('No subfolders here. You can still use this folder.');
    fireEvent.click(screen.getByRole('button', { name: 'Use This Folder' }));

    await waitFor(() => expect(screen.getByLabelText('Ingest Folder')).toHaveValue('/media/ingest'));
  });

  it('starts Browse from browseFrom when empty', async () => {
    render(<Field />);
    fireEvent.click(screen.getByRole('button', { name: 'Browse for Ingest Folder' }));
    expect(await screen.findByRole('button', { name: /srv/ })).toBeInTheDocument();
    expect(api.post).toHaveBeenCalledWith('/api/files/browse', { path: '/' }, expect.anything());
  });
});
