import { APIRequestContext, expect, test } from '@playwright/test';
import { existsSync, mkdirSync, rmSync, writeFileSync } from 'node:fs';
import path from 'node:path';

/**
 * Throwaway Inbox rows for the e2e/write flow specs.
 *
 * The backend has no "create a queue row" route that does not need a real file, so a spec
 * writes a few bytes to `<ingest folder>/<folder>/<name>.mkv` and adds it with
 * POST /api/ingress/queue/add-files. The names carry no title the matcher can find, so
 * every row stops at "needs review" and nothing is ever filed into the library.
 *
 * The ingest folder is the stack's first default ingest path (GET /api/ingress/config),
 * or E2E_INGEST_DIR. It has to be a folder this machine can write to: these specs run
 * on the same machine as the backend (a local or throwaway stack). When it cannot be
 * written, the spec that needs rows is skipped with the reason.
 *
 * Cleanup: queue rows cannot be deleted through the API, so `removeQueueFiles` sets each
 * row aside (Dismiss) and deletes the files and the folder. The names are fixed per spec,
 * so a re-run reuses the same rows instead of adding new ones.
 */

export const TEST_PREFIX = 'claude-test';

const OPEN_STATUSES = ['pending', 'processing', 'needs_review', 'auto_assigned', 'failed'];

export type QueueRow = { id: string; file_path: string; file_name: string; status: string };

export const backendApi = (baseURL: string | undefined, apiPath: string) => `${baseURL}/api/backend/api${apiPath}`;

async function ok<T>(response: Awaited<ReturnType<APIRequestContext['get']>>): Promise<T> {
  expect(response.ok(), `${response.url()} -> ${response.status()} ${await response.text()}`).toBeTruthy();
  return (await response.json()) as T;
}

/** The ingest folder the specs write into, or null (with the reason) when this machine cannot. */
export async function ingestDir(request: APIRequestContext, baseURL: string | undefined): Promise<{ dir: string | null; reason: string }> {
  const fromEnv = process.env.E2E_INGEST_DIR;
  let dir = fromEnv;
  if (!dir) {
    const body = await ok<{ data: { defaultIngressPaths?: string[] } }>(await request.get(backendApi(baseURL, '/ingress/config')));
    dir = body.data.defaultIngressPaths?.[0];
  }
  if (!dir) return { dir: null, reason: 'the stack reports no ingest folder; set E2E_INGEST_DIR' };
  if (!existsSync(dir)) {
    return { dir: null, reason: 'the ingest folder is not on this machine; run against a local stack or set E2E_INGEST_DIR' };
  }
  return { dir, reason: '' };
}

export async function getQueueRows(request: APIRequestContext, baseURL: string | undefined): Promise<QueueRow[]> {
  const body = await ok<{ data: { items: QueueRow[] } }>(await request.get(backendApi(baseURL, '/ingress/queue/items')));
  return body.data.items;
}

/**
 * Wait until every row is past matching. The processor may be paused (watcher stopped, or
 * "match automatically" off), so each round also asks for pending files to be processed.
 */
export async function waitForReview(request: APIRequestContext, baseURL: string | undefined, paths: string[]): Promise<QueueRow[]> {
  let rows: QueueRow[] = [];
  await expect
    .poll(
      async () => {
        rows = (await getQueueRows(request, baseURL)).filter((row) => paths.includes(row.file_path));
        if (rows.some((row) => row.status === 'pending')) {
          await request.post(backendApi(baseURL, '/ingress/queue/process-pending'), { data: { maxItems: 25 } });
        }
        return rows.length === paths.length && rows.every((row) => row.status === 'needs_review');
      },
      { timeout: 60_000, intervals: [500, 1_000, 2_000] },
    )
    .toBe(true);
  return rows;
}

/**
 * A running watcher queues a new file once it has been still for the stability wait plus the
 * debounce, and queuing it again puts a row that already needs review back to pending. So the
 * files are added only after that window has passed. Nothing in the UI or API says the
 * watcher is done with a file, hence a wait bounded by the stack's own two settings.
 */
async function letWatcherSettle(request: APIRequestContext, baseURL: string | undefined) {
  const watcher = await ok<{ data: { is_running?: boolean } }>(await request.get(backendApi(baseURL, '/ingress/watcher/status')));
  if (!watcher.data.is_running) return;
  const config = await ok<{ data: { fileStabilityWaitSeconds?: number; debounceSeconds?: number } }>(
    await request.get(backendApi(baseURL, '/ingress/config')),
  );
  const seconds = Number(config.data.fileStabilityWaitSeconds ?? 0) + Number(config.data.debounceSeconds ?? 0) + 3;
  await new Promise((resolve) => setTimeout(resolve, Math.min(seconds, 30) * 1000));
}

/** Write `names` into `<ingest>/<folder>/` and queue them; resolves when each one needs review. */
export async function createQueueFiles(
  request: APIRequestContext,
  baseURL: string | undefined,
  root: string,
  folder: string,
  names: string[],
): Promise<{ folderPath: string; rows: QueueRow[] }> {
  expect(folder.startsWith(TEST_PREFIX)).toBe(true);
  const folderPath = path.join(root, folder);
  mkdirSync(folderPath, { recursive: true });
  const paths = names.map((name) => {
    expect(name.startsWith(TEST_PREFIX)).toBe(true);
    const filePath = path.join(folderPath, name);
    // Not a real video: the matcher reads only the name, and MediaInfo finds no duration.
    writeFileSync(filePath, `${TEST_PREFIX} placeholder\n`);
    return filePath;
  });
  await letWatcherSettle(request, baseURL);
  const added = await ok<{ data: { added: unknown[]; errors: unknown[] } }>(
    await request.post(backendApi(baseURL, '/ingress/queue/add-files'), { data: { filePaths: paths, priority: 10 } }),
  );
  expect(added.data.errors).toEqual([]);
  const rows = await waitForReview(request, baseURL, paths);
  // A re-run's rows still carry the "file is gone" mark from the last cleanup until the next
  // check, and the To-Do list leaves such rows out. Run the quick check the Inbox runs when
  // it opens (closeMoved=false: nothing is closed); it clears the mark for files that are back.
  const checked = await request.post(backendApi(baseURL, '/ingress/queue/missing/check?closeMoved=false'));
  expect(checked.ok(), await checked.text()).toBeTruthy();
  // Same order as `names`.
  return { folderPath, rows: paths.map((p) => rows.find((row) => row.file_path === p)!) };
}

/** Set every open row under `folderPath` aside, then delete the files and the folder. */
export async function removeQueueFiles(request: APIRequestContext, baseURL: string | undefined, folderPath: string) {
  if (!path.basename(folderPath).startsWith(TEST_PREFIX)) throw new Error(`refusing to remove ${folderPath}`);
  const rows = (await getQueueRows(request, baseURL)).filter((row) => row.file_path.startsWith(folderPath + path.sep));
  for (const row of rows) {
    if (!OPEN_STATUSES.includes(row.status)) continue;
    const response = await request.post(backendApi(baseURL, '/ingress/queue/dismiss'), { data: { itemId: row.id } });
    expect([200, 404, 409], await response.text()).toContain(response.status());
  }
  rmSync(folderPath, { recursive: true, force: true });
}

/** Skip the calling test with a reason when the ingest folder cannot be written from here. */
export function skipUnless(dir: string | null, reason: string) {
  test.skip(!dir, `Needs a writable ingest folder: ${reason}`);
}
