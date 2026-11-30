import { create } from 'zustand';
import {
  ANNOUNCED_STORAGE_KEY,
  DEFAULT_PREFS,
  PREFS_STORAGE_KEY,
  parseAnnounced,
  parsePrefs,
  type AnnouncedLog,
  type NotificationKind,
  type NotificationPrefs,
} from '@/service/notifications/notificationModel';

/**
 * The browser-notification switches (Settings > Notifications), kept per browser: the browser's
 * permission is per browser too. Shared by the Settings page and the shell's NotificationWatcher.
 */
interface NotificationPrefsState {
  prefs: NotificationPrefs;
  hydrated: boolean;
  hydrate: () => void;
  setEnabled: (enabled: boolean) => void;
  setKind: (kind: NotificationKind, on: boolean) => void;
}

function readStorage(key: string): string | null {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeStorage(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    // Storage blocked: the switches then last for this page load only.
  }
}

const useNotificationPrefsStore = create<NotificationPrefsState>((set, get) => {
  const save = (prefs: NotificationPrefs) => {
    writeStorage(PREFS_STORAGE_KEY, JSON.stringify(prefs));
    set({ prefs });
  };
  return {
    prefs: DEFAULT_PREFS,
    hydrated: false,
    hydrate: () => {
      if (get().hydrated) return;
      set({ prefs: parsePrefs(readStorage(PREFS_STORAGE_KEY)), hydrated: true });
    },
    setEnabled: (enabled) => save({ ...get().prefs, enabled }),
    setKind: (kind, on) => save({ ...get().prefs, kinds: { ...get().prefs.kinds, [kind]: on } }),
  };
});

export function readAnnouncedLog(): AnnouncedLog {
  return parseAnnounced(readStorage(ANNOUNCED_STORAGE_KEY));
}

export function writeAnnouncedLog(log: AnnouncedLog): void {
  writeStorage(ANNOUNCED_STORAGE_KEY, JSON.stringify(log));
}

/** Test helper. */
export function resetNotificationPrefsStore(): void {
  useNotificationPrefsStore.setState({ prefs: DEFAULT_PREFS, hydrated: false });
}

/** 'unsupported' when this browser has no notifications at all. */
export type BrowserPermission = NotificationPermission | 'unsupported';

export function browserPermission(): BrowserPermission {
  if (typeof window === 'undefined' || typeof window.Notification === 'undefined') return 'unsupported';
  return window.Notification.permission;
}

/** Asks the browser, once, when the person switches notifications on. */
export async function requestBrowserPermission(): Promise<BrowserPermission> {
  const current = browserPermission();
  if (current !== 'default') return current;
  try {
    return await window.Notification.requestPermission();
  } catch {
    return browserPermission();
  }
}

export default useNotificationPrefsStore;
