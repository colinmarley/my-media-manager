import React from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import ExtrasTypeSelector from '../../src/app/rip/_components/ExtrasTypeSelector';

const openMenu = () => fireEvent.mouseDown(screen.getByRole('combobox'));

describe('ExtrasTypeSelector', () => {
  it('offers the ripper\'s own list when it has one', () => {
    render(
      <ExtrasTypeSelector
        value=""
        onChange={vi.fn()}
        options={[{ value: 'trailer', label: 'Trailer', suffix: 'trailer' }, { value: 'clip', label: 'Clip', suffix: 'clip' }]}
      />,
    );
    openMenu();
    const options = within(screen.getByRole('listbox')).getAllByRole('option').map((o) => o.textContent);
    expect(options).toEqual(['Main Feature', 'Trailer', 'Clip']);
  });

  it('falls back to the library\'s categories without one', () => {
    render(<ExtrasTypeSelector value="deleted_scene" onChange={vi.fn()} options={null} />);
    expect(screen.getAllByText('Deleted Scene').length).toBeGreaterThan(0);
    openMenu();
    const options = within(screen.getByRole('listbox')).getAllByRole('option');
    expect(options).toHaveLength(12);
  });
});
