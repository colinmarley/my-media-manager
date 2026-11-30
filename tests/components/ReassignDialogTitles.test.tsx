/** U13: the two "reassign" dialogs are titled by what they do. */
import React from 'react';
import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ get: vi.fn(async () => []), post: vi.fn(), put: vi.fn(), delete: vi.fn() }));
vi.mock('@/service/api/apiClient', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/service/api/apiClient')>()),
  api,
}));

// These two files rely on the automatic JSX runtime (no React import); the tests use the classic one.
(globalThis as { React?: typeof React }).React = React;

import DiskReassignDialog from '@/app/titles/_components/DiskReassignDialog';
import ReassignFilesDialog from '@/app/titles/_components/ReassignFilesDialog';

describe('reassign dialog titles', () => {
  it('the dialog that moves files on disk says so', () => {
    render(
      <DiskReassignDialog
        open mode="file" sourcePath="/library/Movies/A/A.mkv" sourceLabel="A.mkv"
        currentMediaType="movie" onClose={vi.fn()} onReassigned={vi.fn()}
      />,
    );
    expect(screen.getByRole('heading', { name: 'Move files to another title' })).toBeInTheDocument();
  });

  it('the dialog that moves a disc record says so', () => {
    render(
      <ReassignFilesDialog
        open fromMediaId="m1" fromMediaTitle="Alien"
        selectedDiscs={[{ id: 'd1', title: 'Alien', fileNames: ['Alien.mkv'] }]}
        onClose={vi.fn()} onReassigned={vi.fn()}
      />,
    );
    expect(screen.getByRole('heading', { name: 'Move disc to another title' })).toBeInTheDocument();
  });
});
