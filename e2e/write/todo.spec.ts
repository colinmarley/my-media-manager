import { test, expect, Page, APIRequestContext } from '@playwright/test';
import { login } from '../support/auth';
import { backendApi, createQueueFiles, ingestDir, removeQueueFiles, skipUnless, type QueueRow } from './fixtures/queueFixtures';

/**
 * The To-Do list (/todo) end to end: the kind tabs and their counts, filtering by kind,
 * dismissing (until it changes, and for 30 days) and restoring, and an item's link.
 *
 * One throwaway Inbox file is queued in beforeAll: a file held for review is a
 * "Needs assignment" item. afterAll sets it aside and deletes it, and any dismissal a test
 * made is removed in its own finally. Writes to the stack BASE_URL points at: a local or
 * throwaway stack only.
 */

const FOLDER = 'claude-test-e2e-todo';
const NAME = 'claude-test-zqxv-todo-a.mkv';
const ITEM_TITLE = `Assign ${NAME}`;

// The kinds as the page lists them (src/service/attention/attentionModel.ts), then Dismissed.
const KIND_LABELS = [
  'Needs assignment', 'Needs renaming', 'Needs a second look', 'Possible duplicates', 'Missing files',
  'No source disc', 'Missing episodes', 'Name check', 'No technical details', 'Better copy owned', 'Unripped discs',
];

type Dismissal = { id: string; subjectType: string; subjectId: string };

async function removeDismissals(request: APIRequestContext, baseURL: string | undefined, subjectId: string) {
  const response = await request.get(backendApi(baseURL, '/attention/dismissals'));
  expect(response.ok()).toBeTruthy();
  const { dismissals } = (await response.json()) as { dismissals: Dismissal[] };
  for (const row of dismissals.filter((d) => d.subjectId === subjectId)) {
    const deleted = await request.delete(backendApi(baseURL, `/attention/dismiss/${row.id}`));
    expect([200, 204, 404]).toContain(deleted.status());
  }
}

test.describe('To-Do', { tag: '@flows' }, () => {
  test.describe.configure({ mode: 'serial' });

  let setupPage: Page;
  let folderPath: string | null = null;
  let row: QueueRow;

  test.beforeAll(async ({ browser }, testInfo) => {
    testInfo.setTimeout(120_000);
    const baseURL = testInfo.project.use.baseURL;
    setupPage = await browser.newPage({ baseURL });
    await login(setupPage);
    const { dir, reason } = await ingestDir(setupPage.request, baseURL);
    skipUnless(dir, reason);
    let rows: QueueRow[];
    ({ folderPath, rows } = await createQueueFiles(setupPage.request, baseURL, dir!, FOLDER, [NAME]));
    row = rows[0];
    // A dismissal left by an interrupted earlier run would hide the item.
    await removeDismissals(setupPage.request, baseURL, row.id);
  });

  test.afterAll(async ({}, testInfo) => {
    const baseURL = testInfo.project.use.baseURL;
    try {
      if (row) await removeDismissals(setupPage.request, baseURL, row.id);
      if (folderPath) await removeQueueFiles(setupPage.request, baseURL, folderPath);
    } finally {
      await setupPage?.close();
    }
  });

  const itemRow = (page: Page) => page.getByRole('row').filter({ hasText: ITEM_TITLE });

  // Signs in once per page: /login on a signed-in page shows the app, not the form.
  async function openNeedsAssignment(page: Page, signIn = true) {
    if (signIn) await login(page);
    await page.goto('/todo?kind=needs_assignment');
    await expect(page.getByRole('tab', { name: /^Needs assignment/ })).toHaveAttribute('aria-selected', 'true');
    await page.getByLabel('Search titles and files').fill('claude-test-zqxv-todo');
    await expect(itemRow(page)).toBeVisible();
  }

  test('the list loads with every kind and its count', async ({ page }) => {
    await login(page);
    await page.goto('/todo');
    await expect(page.getByRole('heading', { level: 1, name: 'To-Do' })).toBeVisible();
    const tabs = page.getByRole('tablist', { name: 'To-Do categories' }).getByRole('tab');
    await expect(tabs).toHaveCount(KIND_LABELS.length + 1);
    // Counts arrive with the summary; the test file makes "Needs assignment" at least 1.
    await expect(page.getByRole('tab', { name: /^Needs assignment \([1-9][\d,]*\)$/ })).toBeVisible();
    for (const [index, label] of KIND_LABELS.entries()) {
      // Possible duplicates has its own (fixme) test below.
      if (label === 'Possible duplicates') continue;
      await expect(tabs.nth(index)).toHaveText(new RegExp(`^${label} \\(\\d[\\d,]*\\)$`));
    }
    await expect(tabs.last()).toHaveText('Dismissed');
    await expect(page.getByRole('button', { name: 'Refresh' })).toBeEnabled();
  });

  test('the Possible duplicates tab shows its count', async ({ page }) => {
    test.fixme(true, 'ATTENTION_KIND_KEYS in AttentionService.ts leaves out possible_duplicate, so its count is dropped');
    await login(page);
    await page.goto('/todo');
    await expect(page.getByRole('tab', { name: /^Possible duplicates \(\d[\d,]*\)$/ })).toBeVisible();
  });

  test('a kind tab filters the list', async ({ page }) => {
    await openNeedsAssignment(page);
    await expect(page.getByRole('table', { name: 'Needs assignment' })).toBeVisible();

    await page.getByRole('tab', { name: /^Missing files/ }).click();
    await expect(page).toHaveURL(/[?&]kind=missing_file\b/);
    await expect(page.getByRole('tab', { name: /^Missing files/ })).toHaveAttribute('aria-selected', 'true');
    await expect(itemRow(page)).toHaveCount(0);

    await page.getByRole('tab', { name: /^Needs assignment/ }).click();
    await expect(page).toHaveURL(/[?&]kind=needs_assignment\b/);
    await expect(itemRow(page)).toBeVisible();

    await page.getByLabel('Search titles and files').fill('claude-test-zqxv-todo-no-such-file');
    await expect(page.getByText('No matches')).toBeVisible();
  });

  test('dismissing and snoozing hide the item until it is restored', async ({ page }) => {
    const baseURL = test.info().project.use.baseURL;
    await login(page);
    try {
      for (const [choice, hidden] of [['Dismiss until it changes', 'Until it changes'], ['Dismiss for 30 days', /^Until /]] as const) {
        await openNeedsAssignment(page, false);
        await page.getByRole('button', { name: `More actions for ${ITEM_TITLE}` }).click();
        await page.getByRole('menuitem', { name: choice }).click();
        await expect(itemRow(page)).toHaveCount(0);

        await page.getByRole('tab', { name: 'Dismissed' }).click();
        const restore = page.getByRole('button', { name: `Restore queue item ${row.id}` });
        await expect(restore).toBeVisible();
        const dismissedRow = page.getByRole('row').filter({ has: restore });
        // The item column is the row header, so the cells start at Category.
        await expect(dismissedRow.getByRole('cell').nth(0)).toHaveText('Needs assignment');
        await expect(dismissedRow.getByRole('cell').nth(1)).toHaveText(hidden);
        await restore.click();
        await expect(restore).toHaveCount(0);

        await page.getByRole('tab', { name: /^Needs assignment/ }).click();
        await page.getByLabel('Search titles and files').fill('claude-test-zqxv-todo');
        await expect(itemRow(page)).toBeVisible();
      }
    } finally {
      await removeDismissals(page.request, baseURL, row.id);
    }
  });

  test("an item's link opens the Inbox", async ({ page }) => {
    await openNeedsAssignment(page);
    await page.getByRole('button', { name: `More actions for ${ITEM_TITLE}` }).click();
    await page.getByRole('menuitem', { name: 'Open in the Inbox' }).click();
    await expect(page).toHaveURL(/\/inbox$/);
    await expect(page.getByRole('heading', { level: 1, name: 'Inbox' })).toBeVisible();
  });
});
