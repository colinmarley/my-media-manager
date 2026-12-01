import { Page, expect } from '@playwright/test';

/**
 * Returns the passphrase the specs sign in with, read only from E2E_PASSWORD.
 * There is no fallback: docker-compose.yml defaults APP_DEFAULT_PASSWORD to
 * empty, so no passphrase is known in advance for any stack. Throws when the
 * variable is unset or empty; the message never includes a value.
 */
export function requireE2ePassword(): string {
  const password = process.env.E2E_PASSWORD;
  if (!password) {
    throw new Error(
      'E2E_PASSWORD is not set or is empty. Set it to the passphrase of the app under test ' +
      '(BASE_URL) before running the Playwright specs.'
    );
  }
  return password;
}

/**
 * Logs in via the passphrase form with the passphrase from E2E_PASSWORD.
 * Fails before navigating when E2E_PASSWORD is unset or empty.
 */
export async function login(page: Page) {
  const password = requireE2ePassword();
  await page.goto('/login');
  // A failed fill() prints its value in Playwright's call log, so report the
  // failure without it.
  await page.getByLabel('Passphrase').fill(password).catch(() => {
    throw new Error('Could not fill the passphrase field on /login (is this page already signed in?)');
  });
  // Scoped to the form so a "Sign In" control elsewhere on the page can never
  // match ambiguously (the app shell is hidden on /login today).
  await page.locator('form').getByRole('button', { name: /sign in/i }).click();
  await expect(
    page,
    'Login did not redirect to /dashboard. Check that E2E_PASSWORD is the ' +
    'passphrase of the instance at BASE_URL.'
  ).toHaveURL(/\/dashboard/);
}
