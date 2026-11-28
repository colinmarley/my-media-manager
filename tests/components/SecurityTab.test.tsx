import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { vi, describe, it, expect, beforeEach } from 'vitest';

const post = vi.fn();
vi.mock('@/service/api/apiClient', async () => {
  const actual = await vi.importActual<typeof import('../../src/service/api/apiClient')>(
    '../../src/service/api/apiClient',
  );
  return { ...actual, api: { ...actual.api, post: (...args: unknown[]) => post(...args) } };
});

import SecurityTab, { passphraseFormError } from '../../src/app/settings/_components/SecurityTab';
import { ApiError } from '../../src/service/api/apiClient';

function fill(current: string, next: string, confirm: string) {
  fireEvent.change(screen.getByLabelText('Current passphrase'), { target: { value: current } });
  fireEvent.change(screen.getByLabelText('New passphrase'), { target: { value: next } });
  fireEvent.change(screen.getByLabelText('New passphrase again'), { target: { value: confirm } });
  fireEvent.click(screen.getByRole('button', { name: 'Change passphrase' }));
}

describe('passphraseFormError', () => {
  it('accepts a complete, matching form', () => {
    expect(passphraseFormError('old-secret', 'new-secret-1', 'new-secret-1')).toBeNull();
  });

  it('names each problem', () => {
    expect(passphraseFormError('', 'new-secret-1', 'new-secret-1')).toMatch(/current passphrase/);
    expect(passphraseFormError('old-secret', 'short', 'short')).toMatch(/at least 8/);
    expect(passphraseFormError('old-secret', 'new-secret-1', 'new-secret-2')).toMatch(/do not match/);
    expect(passphraseFormError('same-secret', 'same-secret', 'same-secret')).toMatch(/same as the current/);
  });
});

describe('SecurityTab', () => {
  beforeEach(() => {
    post.mockReset();
  });

  it('sends the change and clears the form', async () => {
    post.mockResolvedValue({ changed: true });
    render(<SecurityTab />);
    fill('old-secret', 'new-secret-1', 'new-secret-1');

    await waitFor(() => expect(screen.getByText(/Passphrase changed/)).toBeInTheDocument());
    expect(post).toHaveBeenCalledWith('/auth/change-password', {
      currentPassword: 'old-secret',
      newPassword: 'new-secret-1',
    });
    expect(screen.getByLabelText('Current passphrase')).toHaveValue('');
    expect(screen.getByLabelText('New passphrase')).toHaveValue('');
  });

  it('does not call the backend when the new passphrases differ', () => {
    render(<SecurityTab />);
    fill('old-secret', 'new-secret-1', 'new-secret-2');
    expect(post).not.toHaveBeenCalled();
    expect(screen.getByText(/do not match/)).toBeInTheDocument();
  });

  it('says so when the current passphrase is wrong, and keeps the form', async () => {
    post.mockRejectedValue(new ApiError(401, '{"detail":"Current password is incorrect"}'));
    render(<SecurityTab />);
    fill('not-it', 'new-secret-1', 'new-secret-1');

    expect(await screen.findByRole('alert')).toHaveTextContent('The current passphrase is not correct.');
    expect(screen.getByLabelText('New passphrase')).toHaveValue('new-secret-1');
  });
});
