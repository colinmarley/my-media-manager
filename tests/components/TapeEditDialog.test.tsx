import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { vi, describe, it, expect, beforeEach } from 'vitest';

import TapeEditDialog from '../../src/app/discs/_components/TapeEditDialog';
import { CatalogTape } from '../../src/types/catalog/Tape.type';

const createTapeMock = vi.fn();
const mergeTapeMock = vi.fn();

vi.mock('../../src/service/catalog/TapeCatalogService', () => ({
  createTape: (...args: unknown[]) => createTapeMock(...args),
  mergeTape: (...args: unknown[]) => mergeTapeMock(...args),
}));

const EXISTING_TAPE: CatalogTape = {
  id: 'tape-1',
  title: 'Family Vacation 1996',
  videoFiles: [],
  imageFiles: [],
  tapeType: 'vhs',
  tapeLabel: 'VHS_0007',
  brand: 'TDK',
  condition: 'fair',
};

describe('TapeEditDialog', () => {
  beforeEach(() => {
    createTapeMock.mockReset().mockResolvedValue({ id: 'new-tape', title: 'New Tape' });
    mergeTapeMock.mockReset().mockResolvedValue({ id: 'tape-1', title: 'Updated' });
  });

  it('renders in create mode with empty fields', () => {
    render(<TapeEditDialog open tape={null} onClose={vi.fn()} onSaved={vi.fn()} />);
    expect(screen.getByText('New Tape')).toBeInTheDocument();
    expect(screen.getByLabelText('Title', { exact: false })).toHaveValue('');
  });

  it('pre-fills fields in edit mode', () => {
    render(<TapeEditDialog open tape={EXISTING_TAPE} onClose={vi.fn()} onSaved={vi.fn()} />);
    expect(screen.getByText('Edit Tape')).toBeInTheDocument();
    expect(screen.getByLabelText('Title', { exact: false })).toHaveValue('Family Vacation 1996');
    expect(screen.getByLabelText('Physical Label')).toHaveValue('VHS_0007');
  });

  it('shows an error and does not save when title is empty', async () => {
    render(<TapeEditDialog open tape={null} onClose={vi.fn()} onSaved={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: /create tape/i }));
    await waitFor(() => {
      expect(screen.getByText('Title is required')).toBeInTheDocument();
    });
    expect(createTapeMock).not.toHaveBeenCalled();
  });

  it('calls createTape with the entered title and label on save', async () => {
    const onSaved = vi.fn();
    render(<TapeEditDialog open tape={null} onClose={vi.fn()} onSaved={onSaved} />);

    fireEvent.change(screen.getByLabelText('Title', { exact: false }), { target: { value: 'Birthday Party 1998' } });
    fireEvent.change(screen.getByLabelText('Physical Label'), { target: { value: 'VHSC_0002' } });
    fireEvent.click(screen.getByRole('button', { name: /create tape/i }));

    await waitFor(() => {
      expect(createTapeMock).toHaveBeenCalledTimes(1);
    });
    expect(createTapeMock.mock.calls[0][0]).toMatchObject({
      title: 'Birthday Party 1998',
      tapeLabel: 'VHSC_0002',
    });
    expect(onSaved).toHaveBeenCalledWith({ id: 'new-tape', title: 'New Tape' });
  });

  it('calls mergeTape with the tape id on save in edit mode', async () => {
    render(<TapeEditDialog open tape={EXISTING_TAPE} onClose={vi.fn()} onSaved={vi.fn()} />);

    fireEvent.change(screen.getByLabelText('Title', { exact: false }), { target: { value: 'Family Vacation (Restored)' } });
    fireEvent.click(screen.getByRole('button', { name: /save changes/i }));

    await waitFor(() => {
      expect(mergeTapeMock).toHaveBeenCalledTimes(1);
    });
    expect(mergeTapeMock.mock.calls[0][0]).toBe('tape-1');
    expect(mergeTapeMock.mock.calls[0][1]).toMatchObject({ title: 'Family Vacation (Restored)' });
  });

  it('sends a partial edit: only its own fields, a cleared one as null', async () => {
    render(<TapeEditDialog open tape={EXISTING_TAPE} onClose={vi.fn()} onSaved={vi.fn()} />);
    fireEvent.change(screen.getByLabelText('Physical Label'), { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: /save changes/i }));

    await waitFor(() => expect(mergeTapeMock).toHaveBeenCalledTimes(1));
    const body = mergeTapeMock.mock.calls[0][1];
    expect(body.tapeLabel).toBeNull();
    expect(body.brand).toBe('TDK');
    expect(Object.values(body)).not.toContain(undefined);
    // Nothing the dialog does not edit (photos, the id, video files) is sent.
    expect(body).not.toHaveProperty('imageFiles');
    expect(body).not.toHaveProperty('videoFiles');
    expect(body).not.toHaveProperty('id');
  });

  it('says plainly when the tape was deleted elsewhere', async () => {
    mergeTapeMock.mockRejectedValueOnce(new Error('This tape is no longer in the catalog. It may have been deleted elsewhere.'));
    render(<TapeEditDialog open tape={EXISTING_TAPE} onClose={vi.fn()} onSaved={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: /save changes/i }));
    expect(await screen.findByText(/no longer in the catalog/)).toBeInTheDocument();
  });

  it('pre-fills and saves the loan fields', async () => {
    const lent = { ...EXISTING_TAPE, loanedTo: 'Sam', loanedAt: '2026-01-02' };
    render(<TapeEditDialog open tape={lent} onClose={vi.fn()} onSaved={vi.fn()} />);
    expect(screen.getByLabelText('Lent to')).toHaveValue('Sam');
    expect(screen.getByLabelText('Since')).toHaveValue('2026-01-02');

    fireEvent.change(screen.getByLabelText('Returned on'), { target: { value: '2026-01-09' } });
    fireEvent.click(screen.getByRole('button', { name: /save changes/i }));

    await waitFor(() => {
      expect(mergeTapeMock).toHaveBeenCalledTimes(1);
    });
    expect(mergeTapeMock.mock.calls[0][1]).toMatchObject({
      loanedTo: 'Sam', loanedAt: '2026-01-02', returnedAt: '2026-01-09',
    });
  });

  it('does not save a loan starting in the future', async () => {
    render(<TapeEditDialog open tape={EXISTING_TAPE} onClose={vi.fn()} onSaved={vi.fn()} />);
    fireEvent.change(screen.getByLabelText('Lent to'), { target: { value: 'Sam' } });
    fireEvent.change(screen.getByLabelText('Since'), { target: { value: '2999-01-01' } });
    fireEvent.click(screen.getByRole('button', { name: /save changes/i }));

    await waitFor(() => {
      expect(screen.getByText(/can't be in the future/)).toBeInTheDocument();
    });
    expect(mergeTapeMock).not.toHaveBeenCalled();
  });
  describe('storage location', () => {
    const pickStorage = async (name: string) => {
      fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Storage' }));
      fireEvent.click(await screen.findByRole('option', { name }));
    };

    it('saves a Binder location with a MED#### code', async () => {
      render(<TapeEditDialog open tape={null} onClose={vi.fn()} onSaved={vi.fn()} />);
      fireEvent.change(screen.getByLabelText('Title', { exact: false }), { target: { value: 'Birthday 1998' } });
      await pickStorage('Binder');
      fireEvent.change(screen.getByLabelText('Storage ID'), { target: { value: 'MED0100' } });
      fireEvent.click(screen.getByRole('button', { name: /create tape/i }));

      await waitFor(() => expect(createTapeMock).toHaveBeenCalledTimes(1));
      expect(createTapeMock.mock.calls[0][0]).toMatchObject({ storageType: 'Binder', storageId: 'MED0100' });
    });

    it('blocks saving a malformed code', async () => {
      render(<TapeEditDialog open tape={null} onClose={vi.fn()} onSaved={vi.fn()} />);
      fireEvent.change(screen.getByLabelText('Title', { exact: false }), { target: { value: 'Birthday 1998' } });
      await pickStorage('Box');
      fireEvent.change(screen.getByLabelText('Storage ID'), { target: { value: 'BOX-7' } });
      fireEvent.click(screen.getByRole('button', { name: /create tape/i }));

      expect(await screen.findByText(/must look like MED0001/)).toBeInTheDocument();
      expect(createTapeMock).not.toHaveBeenCalled();
    });

    it('clears an existing location', async () => {
      const tape: CatalogTape = { ...EXISTING_TAPE, storageType: 'Box', storageId: 'MED0007' };
      render(<TapeEditDialog open tape={tape} onClose={vi.fn()} onSaved={vi.fn()} />);
      expect(screen.getByLabelText('Storage ID')).toHaveValue('MED0007');

      await pickStorage('None');
      fireEvent.click(screen.getByRole('button', { name: /save changes/i }));

      await waitFor(() => expect(mergeTapeMock).toHaveBeenCalledTimes(1));
      expect(mergeTapeMock.mock.calls[0][1]).toMatchObject({ storageType: null, storageId: null });
    });

    it('keeps an older non-MED#### ID unchanged on save', async () => {
      const tape: CatalogTape = { ...EXISTING_TAPE, storageType: 'Box', storageId: 'box-b' };
      render(<TapeEditDialog open tape={tape} onClose={vi.fn()} onSaved={vi.fn()} />);
      fireEvent.click(screen.getByRole('button', { name: /save changes/i }));

      await waitFor(() => expect(mergeTapeMock).toHaveBeenCalledTimes(1));
      expect(mergeTapeMock.mock.calls[0][1]).toMatchObject({ storageType: 'Box', storageId: 'box-b' });
    });
  });
});
