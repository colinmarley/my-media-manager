/**
 * The To-Do "Fix…" dialog for a name-check finding: it shows each rename or move, leaves out
 * a change the disk check refuses, and carries out only the ticked ones.
 */
import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const service = vi.hoisted(() => ({ getFinding: vi.fn(), previewFinding: vi.fn(), applyFinding: vi.fn() }));
vi.mock('@/service/library/LibraryComplianceService', () => ({ default: service }));

import FindingFixDialog, { blockedReason, isChange } from '@/app/todo/_components/FindingFixDialog';

const action = (id: string, over: Record<string, unknown> = {}) => ({
  id, actionType: 'rename', sourcePath: `/lib/Movie/${id}.mkv`, targetPath: `/lib/Movie/${id} - 1080p.mkv`, payload: {}, selected: true, ...over,
});
const finding = (actions: unknown[]) => ({
  id: 'f1', scanId: 's', mediaType: 'movie', issueType: 'duplicate_main_feature', severity: 'high', confidence: 80,
  currentState: {}, expectedState: {}, status: 'open', actions,
});
const previewRow = (actionId: string, over: Record<string, unknown> = {}) => ({
  actionId, actionType: 'rename', sourceExists: true, targetExists: false, parentFolderExists: true, canApply: true, ...over,
});

describe('FindingFixDialog', () => {
  beforeEach(() => {
    Object.values(service).forEach((fn) => fn.mockReset());
  });

  it('shows the changes, skips a blocked one, and makes only the ticked ones', async () => {
    service.getFinding.mockResolvedValue(finding([action('a'), action('b'), action('n', { actionType: 'noop', sourcePath: null, targetPath: null })]));
    service.previewFinding.mockResolvedValue({
      findingId: 'f1', safeToApply: false,
      actions: [previewRow('a'), previewRow('b', { targetExists: true, canApply: false })],
    });
    service.applyFinding.mockResolvedValue({ success: true, results: [{ actionId: 'a', actionType: 'rename', success: true }] });
    const onApplied = vi.fn();
    const onClose = vi.fn();
    render(<FindingFixDialog findingId="f1" title="Possible duplicate main feature" onClose={onClose} onApplied={onApplied} />);

    expect(await screen.findByText('/lib/Movie/a - 1080p.mkv')).toBeInTheDocument();
    // The preview is asked about the renames only, never the no-op.
    expect(service.previewFinding).toHaveBeenCalledWith('f1', ['a', 'b']);
    expect(screen.getByText('Something with the new name is already there.')).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: 'Rename /lib/Movie/b.mkv' })).toBeDisabled();
    expect(screen.getByRole('checkbox', { name: 'Rename /lib/Movie/a.mkv' })).toBeChecked();

    fireEvent.click(screen.getByRole('button', { name: 'Make 1 change' }));
    await waitFor(() => expect(service.applyFinding).toHaveBeenCalledWith('f1', ['a']));
    await waitFor(() => expect(onApplied).toHaveBeenCalledWith(expect.stringMatching(/^Made 1 change\. You can undo it/), true));
    expect(onClose).toHaveBeenCalled();
  });

  it('says so when a finding has no change the app can make', async () => {
    service.getFinding.mockResolvedValue(finding([action('n', { actionType: 'noop' })]));
    render(<FindingFixDialog findingId="f1" title="Wrong episode name" onClose={vi.fn()} onApplied={vi.fn()} />);
    expect(await screen.findByText(/There is no automatic fix for this one/)).toBeInTheDocument();
    expect(service.previewFinding).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: /^Make/ })).not.toBeInTheDocument();
  });

  it('reports a change that failed and keeps nothing hidden', async () => {
    service.getFinding.mockResolvedValue(finding([action('a')]));
    service.previewFinding.mockResolvedValue({ findingId: 'f1', safeToApply: true, actions: [previewRow('a')] });
    service.applyFinding.mockResolvedValue({ success: false, results: [{ actionId: 'a', actionType: 'rename', success: false, error: 'Destination already exists' }] });
    const onApplied = vi.fn();
    render(<FindingFixDialog findingId="f1" title="x" onClose={vi.fn()} onApplied={onApplied} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Make 1 change' }));
    await waitFor(() => expect(onApplied).toHaveBeenCalledWith('Could not make 1 of 1 changes: Destination already exists', false));
  });

  it('knows what counts as a change and why one is blocked', () => {
    expect(isChange({ actionType: 'move', sourcePath: '/a', targetPath: '/b' })).toBe(true);
    expect(isChange({ actionType: 'rename', sourcePath: '/a', targetPath: '/a' })).toBe(false);
    expect(isChange({ actionType: 'noop', sourcePath: '/a', targetPath: '/b' })).toBe(false);
    expect(blockedReason(previewRow('a') as never)).toBeNull();
    expect(blockedReason(previewRow('a', { sourceExists: false, canApply: false }) as never)).toBe('The file or folder is no longer there.');
  });
});
