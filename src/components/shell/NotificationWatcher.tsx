'use client';

import { useCallback, useEffect, useRef } from 'react';
import { useRouter } from 'next/navigation';
import IngressAutomationService from '@/service/ingress/IngressAutomationService';
import { getBackgroundJobs } from '@/service/system/SystemStatusService';
import useRipperJobsStore from '@/store/useRipperJobsStore';
import useNotificationPrefsStore, {
  browserPermission,
  readAnnouncedLog,
  writeAnnouncedLog,
} from '@/store/useNotificationPrefsStore';
import {
  EMPTY_INBOX_WATCH,
  detectJobNotices,
  detectRipNotices,
  needsServerPoll,
  rememberAnnounced,
  stepInbox,
  unannounced,
  type AppNotice,
  type InboxWatch,
  type JobBaseline,
  type RipBaseline,
} from '@/service/notifications/notificationModel';

/** The Inbox and background-job check. Light: two small reads, only while notifications want them. */
export const NOTIFICATION_POLL_MS = 30_000;

const isHidden = () => typeof document !== 'undefined' && document.visibilityState === 'hidden';

/**
 * Mounted once in the app shell, so it works on every page. Turns changes in data the app
 * already polls into browser notifications (see notificationModel.ts for the rules):
 *   - rips: the sidebar's ripper poll (useRipperJobsStore), no request of its own;
 *   - the Inbox and background jobs: one 30 s poll of the queue status and the job list, run
 *     only while those notifications are on and skipped while the tab is hidden.
 * Renders nothing. Notifications only work while the app is open in a tab.
 */
export default function NotificationWatcher() {
  const router = useRouter();
  const { prefs, hydrate } = useNotificationPrefsStore();
  const ripJobs = useRipperJobsStore((state) => state.jobs);
  const ripUpdatedAt = useRipperJobsStore((state) => state.updatedAt);

  const ripBaseline = useRef<RipBaseline>(null);
  const inboxWatch = useRef<InboxWatch>(EMPTY_INBOX_WATCH);
  const jobBaseline = useRef<JobBaseline>(null);

  useEffect(() => {
    hydrate();
  }, [hydrate]);

  const active = prefs.enabled && browserPermission() === 'granted';

  const show = useCallback((notices: AppNotice[]) => {
    if (!notices.length) return;
    const log = readAnnouncedLog();
    const fresh = unannounced(notices, log);
    if (!fresh.length) return;
    writeAnnouncedLog(rememberAnnounced(log, fresh.map((notice) => notice.key), Date.now()));
    for (const notice of fresh) {
      try {
        // One tag per Inbox batch kind, so two open tabs replace each other's notice.
        const shown = new window.Notification(notice.title, {
          body: notice.body,
          tag: notice.kind === 'inbox' ? 'mmm-inbox' : notice.key,
        });
        shown.onclick = () => {
          window.focus();
          router.push(notice.href);
          shown.close();
        };
      } catch {
        // Some browsers only allow notifications from a service worker; nothing to do here.
      }
    }
  }, [router]);

  // Switching a kind off (or everything) forgets its baseline, so switching it back on starts
  // from what is true then, not from what changed while it was off.
  useEffect(() => {
    if (!active || !prefs.kinds.rips) ripBaseline.current = null;
    if (!active || !prefs.kinds.inbox) inboxWatch.current = EMPTY_INBOX_WATCH;
    if (!active || !prefs.kinds.jobs) jobBaseline.current = null;
  }, [active, prefs.kinds.rips, prefs.kinds.inbox, prefs.kinds.jobs]);

  // Rips: every answer of the sidebar's ripper poll.
  useEffect(() => {
    if (!active || !prefs.kinds.rips || ripUpdatedAt === null) return;
    const { notices, next } = detectRipNotices(ripBaseline.current, ripJobs);
    ripBaseline.current = next;
    show(notices);
  }, [active, prefs.kinds.rips, ripJobs, ripUpdatedAt, show]);

  // The Inbox and background jobs.
  const wantInbox = active && prefs.kinds.inbox;
  const wantJobs = active && prefs.kinds.jobs;
  useEffect(() => {
    if (!active || !needsServerPoll(prefs)) return undefined;
    let cancelled = false;
    let inFlight = false;
    const check = async () => {
      if (inFlight || isHidden()) return;
      inFlight = true;
      try {
        const [queue, jobs] = await Promise.all([
          wantInbox ? IngressAutomationService.getQueueStatus().catch(() => null) : Promise.resolve(null),
          wantJobs ? getBackgroundJobs().catch(() => null) : Promise.resolve(null),
        ]);
        if (cancelled) return;
        const notices: AppNotice[] = [];
        if (wantInbox && queue) {
          const waiting = Number(queue.counts?.needs_review) || 0;
          const { notice, next } = stepInbox(inboxWatch.current, waiting, Date.now());
          inboxWatch.current = next;
          if (notice) notices.push(notice);
        }
        if (wantJobs && jobs) {
          const { notices: failed, next } = detectJobNotices(jobBaseline.current, jobs);
          jobBaseline.current = next;
          notices.push(...failed);
        }
        show(notices);
      } finally {
        inFlight = false;
      }
    };
    void check();
    const timer = setInterval(() => void check(), NOTIFICATION_POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [active, prefs, wantInbox, wantJobs, show]);

  return null;
}
