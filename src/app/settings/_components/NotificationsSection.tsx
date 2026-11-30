'use client';

import React, { useEffect, useState } from 'react';
import { Alert, Box, Button, FormControlLabel, Paper, Stack, Switch, Typography } from '@mui/material';
import useNotificationPrefsStore, {
  browserPermission,
  requestBrowserPermission,
  type BrowserPermission,
} from '@/store/useNotificationPrefsStore';
import { NOTIFICATION_KINDS } from '@/service/notifications/notificationModel';

function BlockedHelp() {
  return (
    <Alert severity="warning" sx={{ mt: 2 }}>
      This browser has blocked notifications from Media Manager. To allow them, click the icon at the left of
      the address bar (a lock or a settings icon), set Notifications to Allow, then reload this page and switch
      notifications on again.
    </Alert>
  );
}

/**
 * Settings > Notifications: the browser's own notifications, per browser. They work while
 * Media Manager is open in a tab, also in the background (there is no push once it is closed).
 */
export default function NotificationsSection() {
  const { prefs, hydrate, setEnabled, setKind } = useNotificationPrefsStore();
  const [permission, setPermission] = useState<BrowserPermission>('default');
  const [asking, setAsking] = useState(false);
  const [testSent, setTestSent] = useState(false);

  useEffect(() => {
    hydrate();
    setPermission(browserPermission());
  }, [hydrate]);

  const unsupported = permission === 'unsupported';
  const blocked = permission === 'denied';
  const on = prefs.enabled && permission === 'granted';

  const toggle = async (next: boolean) => {
    if (!next) {
      setEnabled(false);
      return;
    }
    setAsking(true);
    try {
      const answer = await requestBrowserPermission();
      setPermission(answer);
      setEnabled(answer === 'granted');
    } finally {
      setAsking(false);
    }
  };

  const sendTest = () => {
    try {
      const shown = new window.Notification('Media Manager', { body: 'Notifications are working.', tag: 'mmm-test' });
      shown.onclick = () => {
        window.focus();
        shown.close();
      };
      setTestSent(true);
    } catch {
      setTestSent(false);
    }
  };

  return (
    <Paper variant="outlined" sx={{ p: 2.5, mb: 3 }} id="notifications">
      <Typography variant="h5" component="h2">Browser notifications</Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5, maxWidth: '72ch' }}>
        Media Manager can tell you when a rip finishes, when new files wait in the Inbox, or when a background
        job fails, even while you are on another page or another tab (in the background it checks about once a
        minute). Only while Media Manager is open in a tab: closing the tab stops them. These switches are kept
        in this browser only.
      </Typography>

      {unsupported ? (
        <Alert severity="info" sx={{ mt: 2 }}>This browser does not support notifications.</Alert>
      ) : (
        <>
          <FormControlLabel
            sx={{ mt: 1.5 }}
            control={(
              <Switch
                checked={on}
                disabled={asking}
                onChange={(event) => void toggle(event.target.checked)}
                inputProps={{ 'aria-describedby': 'notifications-switch-help' }}
              />
            )}
            label="Show notifications in this browser"
          />
          <Typography id="notifications-switch-help" variant="caption" color="text.secondary" component="p">
            {permission === 'default'
              ? 'Switching this on asks the browser for permission first.'
              : 'Turn this off at any time; the browser keeps its permission until you change it there.'}
          </Typography>
          {blocked && <BlockedHelp />}
          {prefs.enabled && !blocked && permission !== 'granted' && (
            <Alert severity="info" sx={{ mt: 2 }}>Switch notifications on again to give the browser&apos;s permission.</Alert>
          )}

          <Box component="fieldset" disabled={!on} sx={{ border: 0, p: 0, m: 0, mt: 2 }}>
            <Typography component="legend" variant="subtitle2" sx={{ mb: 0.5 }}>Notify me when</Typography>
            <Stack spacing={0.5}>
              {NOTIFICATION_KINDS.map(({ kind, label, description }) => (
                <Box key={kind}>
                  <FormControlLabel
                    control={<Switch size="small" checked={prefs.kinds[kind]} disabled={!on} onChange={(event) => setKind(kind, event.target.checked)} />}
                    label={label}
                  />
                  <Typography variant="caption" color="text.secondary" component="p" sx={{ ml: 5.5, mt: -0.5 }}>
                    {description}
                  </Typography>
                </Box>
              ))}
            </Stack>
          </Box>

          {on && (
            <Stack direction="row" spacing={1.5} alignItems="center" sx={{ mt: 2 }}>
              <Button variant="outlined" size="small" onClick={sendTest}>Send a test notification</Button>
              {testSent && <Typography variant="caption" color="text.secondary">Sent. If nothing appeared, check the browser&apos;s and the system&apos;s notification settings.</Typography>}
            </Stack>
          )}
        </>
      )}
    </Paper>
  );
}
