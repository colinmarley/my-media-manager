import { test, expect, APIRequestContext, Page } from '@playwright/test';
import { login } from '../support/auth';
import { backendApi } from './fixtures/queueFixtures';

/**
 * Settings (/settings) end to end: every tab renders, a server setting saves, survives a
 * reload and resets to its default, an out-of-range number is refused, and the Status tab
 * shows its connection checks even when services are unreachable.
 *
 * The one setting changed ("Inbox processing history", a retention window, moved by one
 * day) is put back in finally to exactly what it was: its saved value, or the server
 * default when nothing was saved. Writes to the stack BASE_URL points at: a local or
 * throwaway stack only.
 */

// The tabs in page order (src/app/settings/page.tsx) and a heading each one shows.
const TABS: Array<{ value: string; label: string; shows: string }> = [
  { value: 'ingest', label: 'Ingest', shows: 'Folder Paths' },
  { value: 'tape', label: 'Tape', shows: 'Tape Ingest Paths' },
  { value: 'episodes', label: 'Metadata', shows: 'Missing TMDB IDs' },
  { value: 'notifications', label: 'Notifications', shows: 'Browser notifications' },
  { value: 'security', label: 'Security', shows: 'Passphrase' },
  { value: 'server', label: 'Server', shows: 'Server settings' },
  { value: 'status', label: 'Status', shows: 'Connections' },
  { value: 'export', label: 'Export', shows: 'Export' },
];

type ServerSetting = { key: string; label: string; type: string; value: number | boolean; min: number | null; max: number | null; source: string; unit: string | null };

const HARMLESS_KEY = 'retention_ingress_history_days';
const RANGE_KEY = 'inventory_interval_minutes';

async function serverSettings(request: APIRequestContext, baseURL: string | undefined): Promise<ServerSetting[]> {
  const response = await request.get(backendApi(baseURL, '/settings/server'));
  expect(response.ok()).toBeTruthy();
  return (await response.json()).settings;
}

async function patchServer(request: APIRequestContext, baseURL: string | undefined, values: Record<string, number | boolean | null>) {
  return request.patch(backendApi(baseURL, '/settings/server'), { data: { values } });
}

/** Put a setting back to how it was found: the saved value, or the default when none was saved. */
async function restore(request: APIRequestContext, baseURL: string | undefined, before: ServerSetting) {
  const response = await patchServer(request, baseURL, { [before.key]: before.source === 'saved' ? before.value : null });
  expect(response.ok(), await response.text()).toBeTruthy();
  const after = (await serverSettings(request, baseURL)).find((s) => s.key === before.key)!;
  expect({ value: after.value, source: after.source }).toEqual({ value: before.value, source: before.source });
}

const settingItem = (page: Page, label: string) => page.getByRole('listitem', { name: label, exact: true });
const fieldLabel = (s: ServerSetting) => (s.unit ? `${s.label} (${s.unit})` : s.label);

test.describe('Settings', { tag: '@flows' }, () => {
  // Both setting tests write Settings > Server; one at a time keeps each restore exact.
  test.describe.configure({ mode: 'serial' });

  test('every tab renders', async ({ page }) => {
    await login(page);
    await page.goto('/settings');
    await expect(page.getByRole('heading', { level: 1, name: 'Settings' })).toBeVisible();
    const tabs = page.getByRole('tablist', { name: 'Settings sections' }).getByRole('tab');
    await expect(tabs).toHaveText(TABS.map((t) => t.label));

    // Ingest opens first, so it is clicked last (clicking the open tab changes nothing).
    await expect(page.getByRole('tab', { name: 'Ingest', exact: true })).toHaveAttribute('aria-selected', 'true');
    for (const tab of [...TABS.slice(1), TABS[0]]) {
      await page.getByRole('tab', { name: tab.label, exact: true }).click();
      await expect(page).toHaveURL(new RegExp(`[?&]tab=${tab.value}\\b`));
      await expect(page.getByRole('tab', { name: tab.label, exact: true })).toHaveAttribute('aria-selected', 'true');
      const panel = page.getByRole('tabpanel');
      await expect(panel.getByText(tab.shows, { exact: true }).first()).toBeVisible();
      // The error boundary (src/app/error.tsx) offers "Try again"; no tab should land there.
      await expect(page.getByRole('button', { name: 'Try again' })).toHaveCount(0);
    }
  });

  test('a server setting saves, survives a reload and resets to its default', async ({ page }) => {
    const baseURL = test.info().project.use.baseURL;
    await login(page);
    const before = (await serverSettings(page.request, baseURL)).find((s) => s.key === HARMLESS_KEY)!;
    expect(before.type).toBe('int');
    const current = Number(before.value);
    const next = current < (before.max ?? Infinity) ? current + 1 : current - 1;

    try {
      await page.goto('/settings?tab=server');
      const item = settingItem(page, before.label);
      const field = item.getByRole('textbox', { name: fieldLabel(before) });
      await expect(field).toHaveValue(String(current));

      await field.fill(String(next));
      await page.getByRole('button', { name: 'Save changes' }).click();
      await expect(page.getByText('Server settings saved.')).toBeVisible();
      await expect(item.getByText('Changed here')).toBeVisible();

      await page.reload();
      await expect(field).toHaveValue(String(next));
      await expect(item.getByText('Changed here')).toBeVisible();
      await expect(item.getByText(new RegExp(`In use: ${next} ${before.unit}`))).toBeVisible();

      await item.getByRole('button', { name: 'Reset to default' }).click();
      await expect(item.getByText('Server default', { exact: true })).toBeVisible();
      await expect(item.getByRole('button', { name: 'Reset to default' })).toHaveCount(0);
      const reset = (await serverSettings(page.request, baseURL)).find((s) => s.key === HARMLESS_KEY)!;
      expect(reset.source).toBe('default');
    } finally {
      await restore(page.request, baseURL, before);
    }
  });

  test('the Server tab refuses an out-of-range number', async ({ page }) => {
    const baseURL = test.info().project.use.baseURL;
    await login(page);
    const before = (await serverSettings(page.request, baseURL)).find((s) => s.key === RANGE_KEY)!;
    expect(before.min).toBeGreaterThan(1);
    const tooLow = before.min! - 1;

    try {
      await page.goto('/settings?tab=server');
      const item = settingItem(page, before.label);
      const field = item.getByRole('textbox', { name: fieldLabel(before) });
      await expect(field).toHaveValue(String(before.value));

      await field.fill(String(tooLow));
      await expect(field).toHaveAttribute('aria-invalid', 'true');
      await expect(item.getByText(new RegExp(`^Must be ${before.min}–${before.max}`))).toBeVisible();
      await expect(page.getByRole('button', { name: 'Save changes' })).toBeDisabled();

      await field.fill('not a number');
      await expect(item.getByText('Enter a whole number.')).toBeVisible();
      await expect(page.getByRole('button', { name: 'Save changes' })).toBeDisabled();

      // The server refuses it too, and nothing is saved.
      const refused = await patchServer(page.request, baseURL, { [RANGE_KEY]: tooLow });
      expect(refused.status()).toBe(422);

      await page.reload();
      await expect(field).toHaveValue(String(before.value));
      await expect(field).not.toHaveAttribute('aria-invalid', 'true');
    } finally {
      await restore(page.request, baseURL, before);
    }
  });

  test('the Status tab shows each connection check, reachable or not', async ({ page }) => {
    await login(page);
    await page.goto('/settings?tab=status');
    await expect(page.getByRole('heading', { name: 'Connections' })).toBeVisible();

    const checks = page.getByRole('list', { name: 'Connections' }).getByRole('listitem');
    await expect(checks.first()).toBeVisible();
    const count = await checks.count();
    for (let i = 0; i < count; i += 1) {
      await expect(checks.nth(i).getByText(/^(OK|Not reachable|Not set up)$/)).toBeVisible();
      await expect(checks.nth(i).getByText(/^Checked /)).toBeVisible();
    }

    // A local stack points some services at a dead port; the page reports them, it does not break.
    await page.getByRole('button', { name: 'Check again' }).click();
    await expect(page.getByRole('button', { name: 'Check again' })).toBeEnabled({ timeout: 30_000 });
    await expect(checks).toHaveCount(count);
    await expect(page.getByRole('heading', { name: 'Background jobs' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Try again' })).toHaveCount(0);
  });
});
