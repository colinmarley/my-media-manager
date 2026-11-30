import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import NotificationsSection from '@/app/settings/_components/NotificationsSection';
import { resetNotificationPrefsStore } from '@/store/useNotificationPrefsStore';
import { PREFS_STORAGE_KEY } from '@/service/notifications/notificationModel';

let permission: NotificationPermission = 'default';
let answer: NotificationPermission = 'granted';
const requestPermission = vi.fn(async () => {
  permission = answer;
  return answer;
});
const created: string[] = [];

class FakeNotification {
  static get permission() { return permission; }
  static requestPermission = requestPermission;
  onclick: (() => void) | null = null;
  close = vi.fn();
  constructor(title: string) { created.push(title); }
}

const mainSwitch = () => screen.getByRole('switch', { name: 'Show notifications in this browser' });
const saved = () => JSON.parse(window.localStorage.getItem(PREFS_STORAGE_KEY) ?? 'null');

describe('Settings > Notifications', () => {
  beforeEach(() => {
    permission = 'default';
    answer = 'granted';
    created.length = 0;
    requestPermission.mockClear();
    window.localStorage.clear();
    (window as any).Notification = FakeNotification;
    resetNotificationPrefsStore();
  });

  afterEach(() => {
    delete (window as any).Notification;
  });

  it('says notifications only work while the app is open in a tab', () => {
    render(<NotificationsSection />);
    expect(screen.getByText(/Only while Media Manager is open in a tab/)).toBeInTheDocument();
    expect(mainSwitch()).not.toBeChecked();
  });

  it('asks for the browser\'s permission only when switched on, then turns on', async () => {
    render(<NotificationsSection />);
    expect(requestPermission).not.toHaveBeenCalled();
    await act(async () => { fireEvent.click(mainSwitch()); });
    expect(requestPermission).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(mainSwitch()).toBeChecked());
    expect(saved()).toMatchObject({ enabled: true });

    // Per-kind switches are usable once on, and saved.
    const inbox = screen.getByRole('switch', { name: 'New files need review' });
    expect(inbox).toBeEnabled();
    fireEvent.click(inbox);
    expect(saved().kinds.inbox).toBe(false);

    fireEvent.click(screen.getByRole('button', { name: 'Send a test notification' }));
    expect(created).toEqual(['Media Manager']);

    fireEvent.click(mainSwitch());
    expect(mainSwitch()).not.toBeChecked();
    expect(saved()).toMatchObject({ enabled: false });
    expect(requestPermission).toHaveBeenCalledTimes(1);
  });

  it('stays off and explains how to unblock when the browser says no', async () => {
    answer = 'denied';
    render(<NotificationsSection />);
    await act(async () => { fireEvent.click(mainSwitch()); });
    expect(mainSwitch()).not.toBeChecked();
    expect(screen.getByText(/has blocked notifications from Media Manager/)).toBeInTheDocument();
    expect(screen.getByRole('switch', { name: 'A rip finishes or fails' })).toBeDisabled();
  });

  it('shows the blocked help straight away when the browser already blocks them', () => {
    permission = 'denied';
    render(<NotificationsSection />);
    expect(screen.getByText(/set Notifications to Allow/)).toBeInTheDocument();
  });

  it('says so when the browser has no notifications', () => {
    delete (window as any).Notification;
    render(<NotificationsSection />);
    expect(screen.getByText('This browser does not support notifications.')).toBeInTheDocument();
  });
});
