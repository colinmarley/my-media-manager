import React from 'react';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { vi, describe, it, expect, beforeEach } from 'vitest';

import EditExtraDialog from '../../src/app/titles/_components/detail/EditExtraDialog';
import { ApiError } from '../../src/service/api/apiClient';
import { MediaFile } from '../../src/types/library/MediaFile.type';

const changeExtraType = vi.hoisted(() => vi.fn());

vi.mock('../../src/service/library/MediaFilesService', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../src/service/library/MediaFilesService')>()),
  changeExtraType,
}));

const SHOW = 'TV Shows/Burn Notice (2007) [imdbid-tt0810788]';

const OLD_EXTRA = {
  id: 'x1',
  fileName: 'Burn Notice (2007) 8-scene.mkv',
  role: 'extra',
  seasonNumber: 1,
  relativePath: `${SHOW}/Season 01/Burn Notice (2007) 8-scene.mkv`,
} as MediaFile;

const FOLDER_EXTRA = {
  id: 'x2',
  fileName: 'Alternate opening.mkv',
  role: 'extra',
  seasonNumber: null,
  relativePath: `${SHOW}/deleted scenes/Alternate opening.mkv`,
} as MediaFile;

const EPISODE = {
  id: 'e1',
  fileName: 'Burn Notice (2007) S01E13.mkv',
  role: 'episode',
  seasonNumber: 1,
  relativePath: `${SHOW}/Season 01/Burn Notice (2007) S01E13.mkv`,
} as MediaFile;

const result = (overrides: Record<string, unknown> = {}) => ({
  fileId: 'x1',
  category: 'featurette',
  currentCategory: 'scene',
  currentName: OLD_EXTRA.fileName,
  newName: 'Burn Notice (2007) 1.mkv',
  currentPath: `/library/${OLD_EXTRA.relativePath}`,
  newPath: `/library/${SHOW}/Season 01/featurettes/Burn Notice (2007) 1.mkv`,
  currentRelativePath: OLD_EXTRA.relativePath,
  newRelativePath: `${SHOW}/Season 01/featurettes/Burn Notice (2007) 1.mkv`,
  applied: false,
  sidecars: [] as { from: string; to: string }[],
  sidecarErrors: [],
  operations: [],
  nfoTitleUpdated: false,
  file: null,
  name: 'Burn Notice (2007) 1',
  scope: 'season',
  season: 1,
  ...overrides,
});

const pick = (field: string, label: string) => {
  fireEvent.mouseDown(screen.getByRole('combobox', { name: field }));
  fireEvent.click(within(screen.getByRole('listbox')).getByRole('option', { name: label }));
};

const renderDialog = (file: MediaFile | null, props: Partial<React.ComponentProps<typeof EditExtraDialog>> = {}) =>
  render(
    <EditExtraDialog
      file={file}
      isSeries
      seasons={[1, 2, null, 2]}
      onClose={vi.fn()}
      onApplied={vi.fn()}
      {...props}
    />,
  );

describe('EditExtraDialog', () => {
  beforeEach(() => {
    changeExtraType.mockReset();
  });

  it('stays closed without a file', () => {
    renderDialog(null);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(changeExtraType).not.toHaveBeenCalled();
  });

  it('starts from what the extra is now and offers every type and place', () => {
    renderDialog(OLD_EXTRA);
    expect(screen.getByRole('heading', { name: 'Edit extra' })).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Type' })).toHaveTextContent('Scene');
    expect(screen.getByRole('combobox', { name: 'Belongs to' })).toHaveTextContent('Season 1');
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
    expect(changeExtraType).not.toHaveBeenCalled();

    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Belongs to' }));
    expect(within(screen.getByRole('listbox')).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Whole series', 'Season 1', 'Season 2',
    ]);
  });

  it('previews the move with a dry run, fills in the default name, then applies on Save', async () => {
    changeExtraType.mockResolvedValue(result({
      sidecars: [{ from: '/library/a.nfo', to: `/library/${SHOW}/Season 01/featurettes/Burn Notice (2007) 1.nfo` }],
    }));
    const onApplied = vi.fn().mockResolvedValue(undefined);
    const onClose = vi.fn();
    renderDialog(OLD_EXTRA, { onApplied, onClose });

    pick('Type', 'Featurette');
    expect(await screen.findByLabelText('New path')).toHaveTextContent(`${SHOW}/Season 01/featurettes/Burn Notice (2007) 1.mkv`);
    expect(screen.getByLabelText('Current path')).toHaveTextContent(OLD_EXTRA.relativePath!);
    expect(within(screen.getByLabelText('Files that move with it')).getByText('Burn Notice (2007) 1.nfo')).toBeInTheDocument();
    expect(changeExtraType).toHaveBeenCalledWith('x1', { category: 'featurette', scope: 'season', season: 1 }, true);
    expect(screen.getByRole('textbox', { name: 'Name' })).toHaveValue('Burn Notice (2007) 1');

    changeExtraType.mockResolvedValue(result({ applied: true }));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(changeExtraType).toHaveBeenLastCalledWith('x1', { category: 'featurette', scope: 'season', season: 1 }, false);
    expect(onApplied).toHaveBeenCalledWith(expect.objectContaining({ applied: true }));
  });

  it('sends a typed name and a new place, and keeps the name through later changes', async () => {
    changeExtraType.mockResolvedValue(result());
    renderDialog(OLD_EXTRA);
    pick('Type', 'Featurette');
    await screen.findByLabelText('New path');

    fireEvent.change(screen.getByRole('textbox', { name: 'Name' }), { target: { value: 'Making of the pilot' } });
    await waitFor(() => expect(changeExtraType).toHaveBeenLastCalledWith(
      'x1', { category: 'featurette', name: 'Making of the pilot', scope: 'season', season: 1 }, true,
    ));

    pick('Belongs to', 'Whole series');
    await waitFor(() => expect(changeExtraType).toHaveBeenLastCalledWith(
      'x1', { category: 'featurette', name: 'Making of the pilot', scope: 'series' }, true,
    ));
    expect(screen.getByRole('textbox', { name: 'Name' })).toHaveValue('Making of the pilot');
  });

  it('keeps the free name of an extra already in a type folder', async () => {
    changeExtraType.mockResolvedValue(result({ fileId: 'x2' }));
    renderDialog(FOLDER_EXTRA);
    expect(screen.getByRole('combobox', { name: 'Type' })).toHaveTextContent('Deleted Scene');
    expect(screen.getByRole('textbox', { name: 'Name' })).toHaveValue('Alternate opening');
    expect(screen.getByRole('combobox', { name: 'Belongs to' })).toHaveTextContent('Whole series');

    pick('Type', 'Featurette');
    await waitFor(() => expect(changeExtraType).toHaveBeenCalledWith(
      'x2', { category: 'featurette', name: 'Alternate opening', scope: 'series' }, true,
    ));
  });

  it('turns an episode into an extra once a type is chosen', async () => {
    changeExtraType.mockResolvedValue(result({ fileId: 'e1', currentCategory: null }));
    renderDialog(EPISODE);
    expect(screen.getByRole('heading', { name: 'Make this an extra' })).toBeInTheDocument();
    expect(screen.getByText('Choose a type to see where it goes.')).toBeInTheDocument();
    pick('Type', 'Deleted Scene');
    await waitFor(() => expect(changeExtraType).toHaveBeenCalledWith(
      'e1', { category: 'deleted_scene', scope: 'season', season: 1 }, true,
    ));
  });

  it('shows why a change is refused and keeps Save disabled', async () => {
    changeExtraType.mockRejectedValue(
      new ApiError(409, JSON.stringify({ detail: { code: 'SAME_TYPE', message: 'Nothing would change.' } })),
    );
    renderDialog(OLD_EXTRA);
    pick('Belongs to', 'Season 2');
    expect(await screen.findByText('Nothing would change.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
  });

  it('shows a refusal on Save inline and stays open', async () => {
    changeExtraType.mockResolvedValueOnce(result());
    changeExtraType.mockRejectedValueOnce(
      new ApiError(409, JSON.stringify({ detail: { code: 'NAME_TAKEN', message: 'Another extra already has that name.' } })),
    );
    const onClose = vi.fn();
    const onApplied = vi.fn();
    renderDialog(OLD_EXTRA, { onClose, onApplied });
    pick('Type', 'Featurette');
    await screen.findByLabelText('New path');
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Another extra already has that name.')).toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
    expect(onApplied).not.toHaveBeenCalled();
  });

  it('has no place to choose for a movie', () => {
    renderDialog({ ...OLD_EXTRA, seasonNumber: null, relativePath: 'Movies/Heat (1995)/Heat (1995)-scene.mkv' } as MediaFile, { isSeries: false });
    expect(screen.queryByRole('combobox', { name: 'Belongs to' })).not.toBeInTheDocument();
  });
});
