import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import MediaDetailHeaderBar from '../../src/app/titles/_components/detail/MediaDetailHeaderBar';

describe('MediaDetailHeaderBar', () => {
  it('links back to the library and exposes the remove action', () => {
    render(<MediaDetailHeaderBar hasMedia onRemoveFromLibrary={() => {}} />);

    expect(screen.getByRole('link', { name: 'Back to Titles' })).toHaveAttribute(
      'href',
      '/titles'
    );
    expect(screen.getByRole('button', { name: 'Remove from Library' })).toBeInTheDocument();
  });

  it('hides the remove action when the record is still loading', () => {
    render(<MediaDetailHeaderBar hasMedia={false} onRemoveFromLibrary={() => {}} />);

    expect(screen.queryByRole('button', { name: 'Remove from Library' })).not.toBeInTheDocument();
  });

  it('offers "Check library" when a rescan handler is given, and shows the running scan', () => {
    const onRescan = vi.fn();
    const { rerender } = render(<MediaDetailHeaderBar hasMedia onRemoveFromLibrary={() => {}} onRescan={onRescan} />);

    fireEvent.click(screen.getByRole('button', { name: 'Check library' }));
    expect(onRescan).toHaveBeenCalled();

    rerender(<MediaDetailHeaderBar hasMedia onRemoveFromLibrary={() => {}} onRescan={onRescan} scanning />);
    expect(screen.getByRole('button', { name: 'Checking…' })).toBeDisabled();
  });

  it('hides "Check library" without a rescan handler', () => {
    render(<MediaDetailHeaderBar hasMedia onRemoveFromLibrary={() => {}} />);

    expect(screen.queryByRole('button', { name: 'Check library' })).not.toBeInTheDocument();
  });
});
