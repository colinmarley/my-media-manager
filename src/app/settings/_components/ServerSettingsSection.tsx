'use client';

import React, { useCallback, useEffect, useState } from 'react';
import Link from 'next/link';
import {
  Alert, Box, Button, Chip, CircularProgress, FormControlLabel, Paper, Stack, Switch, TextField, Typography,
} from '@mui/material';
import { Save as SaveIcon } from '@mui/icons-material';
import {
  type ServerSetting, type ServerSettingsReport, getServerSettings, numberProblem, rangeText, saveServerSettings,
  valueText,
} from '@/service/system/ServerSettingsService';
import { CONNECTIONS_PANEL_HREF } from '@/service/system/SystemStatusService';

type Draft = Record<string, string | boolean>;

const draftOf = (settings: ServerSetting[]): Draft =>
  Object.fromEntries(settings.map((s) => [s.key, s.type === 'bool' ? Boolean(s.value) : String(s.value)]));

const draftValue = (setting: ServerSetting, draft: Draft): number | boolean =>
  setting.type === 'bool' ? Boolean(draft[setting.key]) : Number(String(draft[setting.key]).trim());

function SettingRow({
  setting, draft, onChange, onReset, busy,
}: {
  setting: ServerSetting;
  draft: Draft;
  onChange: (key: string, value: string | boolean) => void;
  onReset: (setting: ServerSetting) => void;
  busy: boolean;
}) {
  const problem = setting.type === 'int' ? numberProblem(setting, String(draft[setting.key] ?? '')) : null;
  const fromServer = setting.source === 'default';
  return (
    <Box
      component="li"
      aria-label={setting.label}
      sx={{ listStyle: 'none', py: 2, borderTop: 1, borderColor: 'divider', '&:first-of-type': { borderTop: 0 } }}
    >
      <Stack direction="row" spacing={1} alignItems="center" sx={{ flexWrap: 'wrap', rowGap: 0.5 }}>
        <Typography variant="body1" sx={{ fontWeight: 500, flex: '1 1 14rem', minWidth: 0 }}>{setting.label}</Typography>
        <Chip
          size="small"
          variant="outlined"
          color={fromServer ? 'default' : 'primary'}
          label={fromServer ? 'Server default' : 'Changed here'}
        />
      </Stack>
      <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5, maxWidth: '72ch' }}>{setting.description}</Typography>
      <Stack direction="row" spacing={2} alignItems="center" sx={{ mt: 1.5, flexWrap: 'wrap', rowGap: 1 }}>
        {setting.type === 'bool' ? (
          <FormControlLabel
            control={(
              <Switch
                checked={Boolean(draft[setting.key])}
                onChange={(e) => onChange(setting.key, e.target.checked)}
                inputProps={{ 'aria-label': setting.label }}
              />
            )}
            label={draft[setting.key] ? 'On' : 'Off'}
          />
        ) : (
          <TextField
            size="small"
            label={setting.unit ? `${setting.label} (${setting.unit})` : setting.label}
            value={String(draft[setting.key] ?? '')}
            onChange={(e) => onChange(setting.key, e.target.value)}
            error={Boolean(problem)}
            helperText={problem ?? rangeText(setting)}
            inputProps={{ inputMode: 'numeric' }}
            sx={{ width: '16rem', maxWidth: '100%' }}
          />
        )}
        {!fromServer && (
          <Button size="small" onClick={() => onReset(setting)} disabled={busy}>Reset to default</Button>
        )}
      </Stack>
      {/* The variable name has no spaces: let it break so a phone-width page does not scroll sideways. */}
      <Typography variant="caption" color="text.secondary" component="p" sx={{ mt: 1, overflowWrap: 'anywhere' }}>
        In use: {valueText(setting, setting.value)} · Server default: {valueText(setting, setting.default)} ({setting.envVar})
        {' · '}Applies: {setting.applies}
      </Typography>
      {setting.restartNeeded && (
        <Typography variant="caption" color="warning.main" component="p">Takes effect after a restart.</Typography>
      )}
      {setting.note && (
        <Typography variant="caption" color="text.secondary" component="p">{setting.note}</Typography>
      )}
    </Box>
  );
}

/** Server settings that are safe to change while it runs, then what only the server's environment sets. */
export default function ServerSettingsSection() {
  const [report, setReport] = useState<ServerSettingsReport | null>(null);
  const [draft, setDraft] = useState<Draft>({});
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);

  const take = useCallback((next: ServerSettingsReport) => {
    setReport(next);
    setDraft(draftOf(next.settings));
  }, []);

  useEffect(() => {
    getServerSettings()
      .then(take)
      .catch((err) => setError(err instanceof Error && err.message ? err.message : 'Could not load the server settings.'));
  }, [take]);

  const settings = report?.settings ?? [];
  const changed = settings.filter((s) => draftValue(s, draft) !== s.value && String(draft[s.key]).trim() !== '');
  const problems = settings.filter((s) => s.type === 'int' && numberProblem(s, String(draft[s.key] ?? '')));

  const send = async (values: Record<string, number | boolean | null>) => {
    setBusy(true); setError(null); setSaved(false);
    try {
      take(await saveServerSettings(values));
      setSaved(true);
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : 'Could not save the server settings.');
    } finally {
      setBusy(false);
    }
  };

  const save = () => void send(Object.fromEntries(changed.map((s) => [s.key, draftValue(s, draft)])));
  const reset = (setting: ServerSetting) => void send({ [setting.key]: null });

  const groups = Array.from(new Set(settings.map((s) => s.group)));

  return (
    <>
      <Paper variant="outlined" sx={{ p: 2.5, mb: 3 }}>
        <Typography variant="h5" component="h2">Server settings</Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5, maxWidth: '72ch' }}>
          Settings the server otherwise takes from its environment. A value saved here wins over the
          environment until you reset it.
        </Typography>

        {error && <Alert severity="error" sx={{ mt: 2 }}>{error}</Alert>}
        {saved && <Alert severity="success" sx={{ mt: 2 }}>Server settings saved.</Alert>}
        {!report && !error && (
          <Box sx={{ py: 4, textAlign: 'center' }}><CircularProgress /></Box>
        )}

        {groups.map((group) => (
          <Box key={group} sx={{ mt: 3 }}>
            <Typography variant="subtitle1" component="h3" fontWeight={600}>{group}</Typography>
            <Box component="ul" sx={{ p: 0, m: 0 }} aria-label={group}>
              {settings.filter((s) => s.group === group).map((s) => (
                <SettingRow
                  key={s.key}
                  setting={s}
                  draft={draft}
                  busy={busy}
                  onChange={(key, value) => { setSaved(false); setDraft((d) => ({ ...d, [key]: value })); }}
                  onReset={reset}
                />
              ))}
            </Box>
          </Box>
        ))}

        {report && (
          <Button
            variant="contained"
            sx={{ mt: 2 }}
            startIcon={busy ? <CircularProgress size={16} color="inherit" /> : <SaveIcon />}
            onClick={save}
            disabled={busy || changed.length === 0 || problems.length > 0}
          >
            Save changes
          </Button>
        )}
      </Paper>

      {report && (
        <Paper variant="outlined" sx={{ p: 2.5, mb: 3 }}>
          <Typography variant="h5" component="h2">Set on the server only</Typography>
          <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5, maxWidth: '72ch' }}>
            Where the server sends requests, and its keys and passwords. These come from the server&apos;s
            environment and cannot be changed here. Keys and passwords are never shown.
          </Typography>
          <Box component="ul" sx={{ p: 0, m: 0, mt: 1 }} aria-label="Set on the server only">
            {report.readOnly.map((item) => (
              <Box component="li" key={item.key} aria-label={item.label} sx={{ listStyle: 'none', py: 1, borderTop: 1, borderColor: 'divider', '&:first-of-type': { borderTop: 0 } }}>
                <Stack direction="row" spacing={1} alignItems="center" sx={{ flexWrap: 'wrap', rowGap: 0.5 }}>
                  <Typography variant="body1" sx={{ fontWeight: 500, flex: '1 1 14rem' }}>{item.label}</Typography>
                  <Chip size="small" variant="outlined" label={item.note} />
                </Stack>
                <Typography variant="body2" color="text.secondary" sx={{ overflowWrap: 'anywhere' }}>{item.value || 'Not set'}</Typography>
              </Box>
            ))}
            {report.secrets.filter((s) => !s.onStatusTab).map((secret) => (
              <Box component="li" key={secret.key} aria-label={secret.label} sx={{ listStyle: 'none', py: 1, borderTop: 1, borderColor: 'divider' }}>
                <Stack direction="row" spacing={1} alignItems="center" sx={{ flexWrap: 'wrap', rowGap: 0.5 }}>
                  <Typography variant="body1" sx={{ fontWeight: 500, flex: '1 1 14rem' }}>{secret.label}</Typography>
                  <Chip size="small" variant={secret.set ? 'filled' : 'outlined'} label={secret.set ? 'Set' : 'Not set'} />
                </Stack>
              </Box>
            ))}
          </Box>
          {report.secrets.some((s) => s.onStatusTab) && (
            <Typography variant="body2" sx={{ mt: 1.5 }}>
              {report.secrets.filter((s) => s.onStatusTab).map((s) => s.label).join(' and ')}:{' '}
              see <Link href={CONNECTIONS_PANEL_HREF}>Status</Link>, which also checks that they work.
            </Typography>
          )}
        </Paper>
      )}
    </>
  );
}
