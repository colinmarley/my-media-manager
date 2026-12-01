import { test, expect, Page } from '@playwright/test';
import { login } from '../support/auth';
import {
  backendApi, createQueueFiles, getQueueRows, ingestDir, removeQueueFiles, skipUnless, waitForReview, type QueueRow,
} from './fixtures/queueFixtures';

/**
 * The Inbox (/inbox) end to end: the flat list and its filters, the group-by-folder view,
 * selection and the bulk actions, the manual assign dialog, dismiss and put back, and the
 * keyboard shortcuts popover.
 *
 * Two throwaway files are queued in beforeAll (see fixtures/queueFixtures.ts) and set aside
 * and deleted in afterAll. Nothing here assumes any other row exists or does not exist.
 * Writes to the stack BASE_URL points at: a local or throwaway stack only.
 */

const FOLDER = 'claude-test-e2e-inbox';
const NAMES = ['claude-test-zqxv-inbox-a.mkv', 'claude-test-zqxv-inbox-b.mkv'];
const SEARCH = 'claude-test-zqxv-inbox';

test.describe('Inbox', { tag: '@flows' }, () => {
  test.describe.configure({ mode: 'serial' });

  let setupPage: Page;
  let folderPath: string | null = null;
  let rows: QueueRow[] = [];

  test.beforeAll(async ({ browser }, testInfo) => {
    testInfo.setTimeout(120_000);
    const baseURL = testInfo.project.use.baseURL;
    setupPage = await browser.newPage({ baseURL });
    await login(setupPage);
    const { dir, reason } = await ingestDir(setupPage.request, baseURL);
    skipUnless(dir, reason);
    ({ folderPath, rows } = await createQueueFiles(setupPage.request, baseURL, dir!, FOLDER, NAMES));
  });

  test.afterAll(async ({}, testInfo) => {
    try {
      if (folderPath) await removeQueueFiles(setupPage.request, testInfo.project.use.baseURL, folderPath);
    } finally {
      await setupPage?.close();
    }
  });

  const fileRow = (page: Page, name: string) => page.getByRole('row').filter({ has: page.getByRole('checkbox', { name: `Select ${name}` }) });

  /** Pick a status in the flat list's filter (opening the menu again if a list refresh closed it). */
  async function chooseStatus(page: Page, option: RegExp) {
    await expect(async () => {
      if (await page.getByRole('listbox').count()) await page.keyboard.press('Escape');
      await page.getByRole('combobox', { name: 'Status' }).click({ timeout: 2_000 });
      await page.getByRole('option', { name: option }).click({ timeout: 2_000 });
    }).toPass({ timeout: 15_000 });
    await expect(page.getByRole('listbox')).toHaveCount(0);
  }

  async function openList(page: Page) {
    await login(page);
    await page.goto('/inbox');
    await expect(page.getByRole('heading', { level: 1, name: 'Inbox' })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Files' })).toBeVisible();
    await page.getByLabel('Search file name or title').fill(SEARCH);
    for (const name of NAMES) await expect(fileRow(page, name)).toBeVisible();
  }

  test('the list loads, and the status filter and search narrow it', async ({ page }) => {
    await login(page);
    await page.goto('/inbox');
    await expect(page.getByRole('heading', { name: 'Files' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'One list' })).toHaveAttribute('aria-pressed', 'true');

    // Status: "All open (n)" by default; "Needs review (n)" keeps both test files.
    const status = page.getByRole('combobox', { name: 'Status' });
    await expect(status).toHaveText(/^All open \(\d[\d,]*\)$/);
    await chooseStatus(page, /^Needs review \(\d[\d,]*\)$/);
    await expect(status).toHaveText(/^Needs review/);

    const search = page.getByLabel('Search file name or title');
    await search.fill(SEARCH);
    for (const name of NAMES) await expect(fileRow(page, name)).toBeVisible();
    await expect(page.getByTestId('inbox-filter-count')).toHaveText(/^2 of \d[\d,]* files$/);

    // A status the files are not in hides them.
    await chooseStatus(page, /^Pending \(/);
    await expect(page.getByText('No files match these filters.')).toBeVisible();

    await chooseStatus(page, /^All open/);
    await search.fill(`${SEARCH}-no-such-file`);
    await expect(page.getByText('No files match these filters.')).toBeVisible();
    await search.fill('');
    await expect(page.getByTestId('inbox-filter-count')).toHaveCount(0);
  });

  test('group by folder lists the test folder and is remembered', async ({ page }) => {
    await login(page);
    await page.goto('/inbox');
    await page.getByRole('button', { name: 'Group by folder' }).click();
    await expect(page.getByRole('heading', { name: 'Review by folder' })).toBeVisible();
    await expect(page.getByTestId('triage-summary')).toHaveText(/groups · .* items/);

    // The search matches the folder path; the two files make one group (labelled by the
    // title read from them, which for these names is "(unparsed)").
    await page.getByLabel('Search path or title').fill(FOLDER);
    await expect(page.getByTestId('triage-summary')).toHaveText('1 groups · 2 items');
    const expand = page.getByRole('button', { name: /^Expand / });
    await expect(expand).toHaveCount(1);
    await expand.click();
    for (const name of NAMES) {
      await expect(page.getByRole('checkbox', { name: `Include ${name} in the batch` })).toBeVisible();
    }

    // The choice survives a reload (kept in this browser only).
    await page.reload();
    await expect(page.getByRole('heading', { name: 'Review by folder' })).toBeVisible();
    await page.getByRole('button', { name: 'One list' }).click();
    await expect(page.getByRole('heading', { name: 'Files' })).toBeVisible();
  });

  test('selecting files enables the bulk actions; the dismiss confirmation can be cancelled', async ({ page }) => {
    await openList(page);
    const bulk = ['Dismiss Selected', 'Assign Selected', 'Accept Selected', 'Mark as extra'];
    for (const name of bulk) await expect(page.getByRole('button', { name })).toBeDisabled();

    await page.getByRole('checkbox', { name: `Select ${NAMES[0]}` }).check();
    await expect(page.getByText('1 selected', { exact: true })).toBeVisible();
    for (const name of bulk) await expect(page.getByRole('button', { name })).toBeEnabled();

    await page.getByRole('button', { name: 'Dismiss Selected' }).click();
    const confirm = page.getByRole('dialog', { name: 'Dismiss 1 file?' });
    await expect(confirm).toBeVisible();
    await confirm.getByRole('button', { name: /cancel/i }).click();
    await expect(confirm).toBeHidden();

    // "Select all" takes every selectable file on the page; the search leaves only the two.
    await page.getByRole('checkbox', { name: 'Select all files' }).check();
    await expect(page.getByText('2 selected', { exact: true })).toBeVisible();
    await page.getByRole('checkbox', { name: 'Select all files' }).uncheck();
    await expect(page.getByRole('button', { name: 'Dismiss Selected' })).toBeDisabled();

    const after = (await getQueueRows(page.request, test.info().project.use.baseURL)).filter((r) => rows.some((t) => t.id === r.id));
    expect(after.map((r) => r.status)).toEqual(['needs_review', 'needs_review']);
  });

  test('the manual assign dialog searches and cancels without assigning', async ({ page }) => {
    await openList(page);
    await fileRow(page, NAMES[0]).getByRole('button', { name: 'Assign manually' }).click();

    const dialog = page.getByRole('dialog', { name: 'Manual Assignment' });
    await expect(dialog).toBeVisible();
    await dialog.getByLabel('Search movie').fill('claude-test zqxv no such film');
    await dialog.getByRole('button', { name: 'Search', exact: true }).click();
    // Whatever the metadata services answer (or if they are unreachable), the search finishes.
    await expect(dialog.getByRole('button', { name: 'Search', exact: true })).toBeEnabled({ timeout: 30_000 });
    await expect(dialog.getByRole('button', { name: /^Assign/ })).toBeDisabled();

    await dialog.getByRole('button', { name: 'Cancel' }).click();
    await expect(dialog).toBeHidden();
    const row = (await getQueueRows(page.request, test.info().project.use.baseURL)).find((r) => r.id === rows[0].id);
    expect(row?.status).toBe('needs_review');
  });

  test('a dismissed file leaves the list and Activity puts it back', async ({ page }) => {
    const baseURL = test.info().project.use.baseURL;
    await openList(page);
    await fileRow(page, NAMES[1]).getByRole('button', { name: 'Dismiss' }).click();
    await expect(fileRow(page, NAMES[1])).toHaveCount(0);
    await expect(fileRow(page, NAMES[0])).toBeVisible();
    await expect
      .poll(async () => (await getQueueRows(page.request, baseURL)).find((r) => r.id === rows[1].id)?.status)
      .toBe('dismissed');

    await page.goto('/activity');
    // Newest first: this test's dismissal is the first "Put back" for the file.
    await page.getByRole('button', { name: `Put back ${NAMES[1]}` }).first().click();
    const confirm = page.getByRole('dialog', { name: `Put ${NAMES[1]} back in the Inbox?` });
    await confirm.getByRole('button', { name: 'Put back' }).click();
    await expect(confirm).toBeHidden();

    await waitForReview(page.request, baseURL, [rows[1].file_path]);
    await page.goto('/inbox');
    await page.getByLabel('Search file name or title').fill(SEARCH);
    await expect(fileRow(page, NAMES[1])).toBeVisible();
  });

  test('the keyboard shortcuts popover opens from its button and with ?', async ({ page }) => {
    await openList(page);
    await page.getByRole('button', { name: 'Keyboard shortcuts' }).click();
    const help = page.getByRole('dialog', { name: 'Keyboard shortcuts' });
    await expect(help).toBeVisible();
    await expect(help.getByText('Dismiss', { exact: true })).toBeVisible();
    await expect(help.getByText('Assign manually', { exact: true })).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(help).toBeHidden();

    // "?" opens it too, once focus is out of the search field.
    await page.getByRole('heading', { name: 'Files' }).click();
    await page.keyboard.press('?');
    await expect(help).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(help).toBeHidden();
  });

  test('the backend still has both test rows open for review', async ({ page }) => {
    // A guard for the cleanup: everything above put back what it changed.
    await login(page);
    const response = await page.request.get(backendApi(test.info().project.use.baseURL, '/ingress/queue/items'));
    const items: QueueRow[] = (await response.json()).data.items;
    expect(items.filter((r) => rows.some((t) => t.id === r.id)).map((r) => r.status)).toEqual(['needs_review', 'needs_review']);
  });
});
