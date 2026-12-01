import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ServerSetting, ServerSettingsReport } from '@/service/system/ServerSettingsService';

vi.mock('next/link', () => ({
  default: React.forwardRef<HTMLAnchorElement, any>(({ href, children, ...rest }, ref) => (
    <a ref={ref} href={typeof href === 'string' ? href : href.pathname} {...rest}>{children}</a>
  )),
}));

const getServerSettings = vi.hoisted(() => vi.fn());
const saveServerSettings = vi.hoisted(() => vi.fn());
vi.mock('@/service/system/ServerSettingsService', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/service/system/ServerSettingsService')>()),
  getServerSettings,
  saveServerSettings,
}));

import ServerSettingsSection from '@/app/settings/_components/ServerSettingsSection';
import { numberProblem, rangeText, valueText } from '@/service/system/ServerSettingsService';

const setting = (over: Partial<ServerSetting>): ServerSetting => ({
  key: 'retention_deleted_records_days',
  label: 'Deleted records',
  group: 'Clean-up (retention)',
  description: 'How long deleted records are kept.',
  type: 'int',
  unit: 'days',
  min: 1,
  max: 3650,
  zeroAllowed: true,
  zeroMeans: 'kept for good',
  value: 180,
  default: 180,
  source: 'default',
  envVar: 'MEDIA_LIBRARY_RETENTION_DELETED_RECORDS_DAYS',
  applies: 'From the next clean-up run.',
  restartNeeded: false,
  note: null,
  ...over,
});

const report = (settings: ServerSetting[]): ServerSettingsReport => ({
  settings,
  readOnly: [
    { key: 'disc_ripper_url', label: 'Disc ripper address', value: 'http://ripper.example:8083', note: 'Set on the server' },
  ],
  secrets: [
    { key: 'omdb_api_key', label: 'OMDb key', set: true, onStatusTab: true },
    { key: 'tmdb_api_key', label: 'TMDB key', set: false, onStatusTab: true },
    { key: 'ripper_service_token', label: 'Disc ripper service token', set: false, onStatusTab: false },
  ],
});

const HOLD = setting({
  key: 'ingress_hold_rip_extras', label: 'Hold ripped extras for review', group: 'Inbox', type: 'bool',
  unit: null, min: null, max: null, zeroAllowed: false, zeroMeans: null, value: true, default: true,
  envVar: 'MEDIA_LIBRARY_INGRESS_HOLD_RIP_EXTRAS', applies: 'At once.',
});

describe('Settings > Server', () => {
  beforeEach(() => {
    getServerSettings.mockReset();
    saveServerSettings.mockReset();
  });

  it('shows each value, where it comes from and when it applies', async () => {
    getServerSettings.mockResolvedValue(report([
      setting({}),
      setting({ key: 'session_length_hours', label: 'Session length', group: 'Sign-in', unit: 'hours', min: 1, max: 8760,
        zeroAllowed: false, value: 12, default: 168, source: 'saved', envVar: 'MEDIA_LIBRARY_SESSION_EXPIRY_HOURS',
        applies: 'For new sign-ins.' }),
    ]));
    render(<ServerSettingsSection />);
    const deleted = await screen.findByRole('listitem', { name: 'Deleted records' });
    expect(within(deleted).getByText('Server default')).toBeInTheDocument();
    expect(within(deleted).queryByRole('button', { name: 'Reset to default' })).not.toBeInTheDocument();
    expect(within(deleted).getByText(/Applies: From the next clean-up run\./)).toBeInTheDocument();

    const session = screen.getByRole('listitem', { name: 'Session length' });
    expect(within(session).getByText('Changed here')).toBeInTheDocument();
    expect(within(session).getByText(/In use: 12 hours · Server default: 168 hours/)).toBeInTheDocument();
    expect(within(session).getByRole('button', { name: 'Reset to default' })).toBeInTheDocument();
  });

  it('saves only what changed, and refuses a value out of range before sending', async () => {
    getServerSettings.mockResolvedValue(report([setting({}), HOLD]));
    saveServerSettings.mockResolvedValue(report([setting({ value: 30, source: 'saved' }), HOLD]));
    render(<ServerSettingsSection />);
    const input = await screen.findByLabelText('Deleted records (days)');
    const save = screen.getByRole('button', { name: 'Save changes' });
    expect(save).toBeDisabled();

    fireEvent.change(input, { target: { value: '9999' } });
    expect(screen.getByText('Must be 1–3650 days, or 0: kept for good.')).toBeInTheDocument();
    expect(save).toBeDisabled();

    fireEvent.change(input, { target: { value: '30' } });
    fireEvent.click(save);
    await waitFor(() => expect(saveServerSettings).toHaveBeenCalledWith({ retention_deleted_records_days: 30 }));
    expect(await screen.findByText('Server settings saved.')).toBeInTheDocument();
  });

  it('a switch saves true or false, and Reset sends null', async () => {
    const changedHold = { ...HOLD, value: false, source: 'saved' as const };
    getServerSettings.mockResolvedValue(report([changedHold]));
    saveServerSettings.mockResolvedValue(report([HOLD]));
    render(<ServerSettingsSection />);
    const row = await screen.findByRole('listitem', { name: 'Hold ripped extras for review' });
    fireEvent.click(within(row).getByRole('button', { name: 'Reset to default' }));
    await waitFor(() => expect(saveServerSettings).toHaveBeenCalledWith({ ingress_hold_rip_extras: null }));
  });

  it('shows the server\'s sentence when a save is refused', async () => {
    getServerSettings.mockResolvedValue(report([HOLD]));
    saveServerSettings.mockRejectedValue(new Error('Hold ripped extras for review must be on or off.'));
    render(<ServerSettingsSection />);
    const row = await screen.findByRole('listitem', { name: 'Hold ripped extras for review' });
    fireEvent.click(row.querySelector('input[type="checkbox"]') as HTMLInputElement);
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    expect(await screen.findByText('Hold ripped extras for review must be on or off.')).toBeInTheDocument();
  });

  it('labels a value the running server cannot use until it restarts', async () => {
    getServerSettings.mockResolvedValue(report([setting({ restartNeeded: true })]));
    render(<ServerSettingsSection />);
    expect(await screen.findByText('Takes effect after a restart.')).toBeInTheDocument();
  });

  it('shows addresses read-only, secrets as set / not set, and sends metadata keys to Status', async () => {
    getServerSettings.mockResolvedValue(report([HOLD]));
    render(<ServerSettingsSection />);
    const ripper = await screen.findByRole('listitem', { name: 'Disc ripper address' });
    expect(within(ripper).getByText('Set on the server')).toBeInTheDocument();
    expect(within(ripper).getByText('http://ripper.example:8083')).toBeInTheDocument();
    expect(within(ripper).queryByRole('textbox')).not.toBeInTheDocument();
    expect(within(screen.getByRole('listitem', { name: 'Disc ripper service token' })).getByText('Not set')).toBeInTheDocument();
    expect(screen.queryByRole('listitem', { name: 'OMDb key' })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Status' })).toHaveAttribute('href', '/settings?tab=status');
  });
});

describe('server settings helpers', () => {
  it('check a typed number against the range like the server does', () => {
    const s = setting({});
    expect(numberProblem(s, '0')).toBeNull();
    expect(numberProblem(s, '3650')).toBeNull();
    expect(numberProblem(s, '3651')).toBe('Must be 1–3650 days, or 0: kept for good.');
    expect(numberProblem(s, '1.5')).toBe('Enter a whole number.');
    expect(numberProblem(setting({ zeroAllowed: false }), '0')).toBe('Must be 1–3650 days.');
    expect(rangeText(HOLD)).toBe('');
    expect(valueText(s, 0)).toBe('0 (kept for good)');
    expect(valueText(HOLD, false)).toBe('Off');
  });
});
