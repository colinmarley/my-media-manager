/**
 * Settings > Server. Routes: backend api/server_settings.py (GET / PATCH /api/settings/server).
 * Keys, the passphrase, the database address and service tokens are never returned: only set / not set.
 */
import { api } from '../api/apiClient';

export interface ServerSetting {
  key: string;
  label: string;
  group: string;
  description: string;
  type: 'int' | 'bool';
  unit: string | null;
  min: number | null;
  max: number | null;
  /** 0 is allowed below `min` and means `zeroMeans` ("never deleted", "only once at startup"). */
  zeroAllowed: boolean;
  zeroMeans: string | null;
  value: number | boolean;
  /** What the server uses when nothing is saved here (its environment variable, else the code default). */
  default: number | boolean;
  source: 'default' | 'saved';
  envVar: string;
  /** When a change is used ("At once.", "From the next clean-up run.", ...). */
  applies: string;
  /** The running server cannot use the current value until it restarts. */
  restartNeeded: boolean;
  /** Why the setting does nothing on this server right now, if it does nothing. */
  note: string | null;
}

export interface ReadOnlyServerValue {
  key: string;
  label: string;
  value: string;
  note: string;
}

export interface ServerSecret {
  key: string;
  label: string;
  set: boolean;
  /** Settings > Status already shows this one (with a live check). */
  onStatusTab: boolean;
}

export interface ServerSettingsReport {
  settings: ServerSetting[];
  readOnly: ReadOnlyServerValue[];
  secrets: ServerSecret[];
}

const PATH = '/api/settings/server';

export function getServerSettings(): Promise<ServerSettingsReport> {
  return api.get<ServerSettingsReport>(PATH);
}

/** Save changes; a null value resets that setting to the server default. */
export function saveServerSettings(values: Record<string, number | boolean | null>): Promise<ServerSettingsReport> {
  return api.patch<ServerSettingsReport>(PATH, { values });
}

/** The range a number setting takes, for its helper text ("1–3650 days, or 0: never deleted"). */
export function rangeText(setting: ServerSetting): string {
  if (setting.type !== 'int' || setting.min == null || setting.max == null) return '';
  const unit = setting.unit ? ` ${setting.unit}` : '';
  const zero = setting.zeroAllowed ? `, or 0: ${setting.zeroMeans ?? 'off'}` : '';
  return `${setting.min}–${setting.max}${unit}${zero}`;
}

/** A sentence when the typed text is not a value the server will take, else null. Mirrors the server. */
export function numberProblem(setting: ServerSetting, text: string): string | null {
  const trimmed = text.trim();
  if (!/^\d+$/.test(trimmed)) return 'Enter a whole number.';
  const n = Number(trimmed);
  if (setting.zeroAllowed && n === 0) return null;
  if ((setting.min != null && n < setting.min) || (setting.max != null && n > setting.max)) {
    return `Must be ${rangeText(setting)}.`;
  }
  return null;
}

/** How a value reads in the page ("180 days", "On"). */
export function valueText(setting: ServerSetting, value: number | boolean): string {
  if (setting.type === 'bool') return value ? 'On' : 'Off';
  if (value === 0 && setting.zeroAllowed && setting.zeroMeans) return `0 (${setting.zeroMeans})`;
  return setting.unit ? `${value} ${setting.unit}` : String(value);
}
