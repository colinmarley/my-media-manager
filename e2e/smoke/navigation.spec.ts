import { test, expect } from '@playwright/test';
import { login } from '../support/auth';

// Read-only: navigates to each major page and asserts it renders without
// erroring, without creating or mutating any data. Safe to run against any
// environment, including production.

test.beforeEach(async ({ page }) => {
  await login(page);
});

test('physical media page loads with Discs/Tapes tabs', async ({ page }) => {
  await page.goto('/discs');
  await expect(page.getByRole('heading', { level: 1, name: 'Discs & Tapes' })).toBeVisible();
  await expect(page.getByRole('tab', { name: /Discs/ })).toBeVisible();
  await expect(page.getByRole('tab', { name: /Tapes/ })).toBeVisible();
});

test('my library page loads', async ({ page }) => {
  await page.goto('/titles');
  await expect(page).toHaveURL(/\/titles/);
  await expect(page.getByRole('heading', { level: 1, name: 'Titles' })).toBeVisible();
});

test('the old Catalog Records and Extras Review addresses land on Titles and the Inbox', async ({ page }) => {
  await page.goto('/admin');
  await expect(page).toHaveURL(/\/titles$/);
  await page.goto('/admin?view=ExtrasReview');
  await expect(page).toHaveURL(/\/inbox\?view=extras/);
});

test('disc ripper page loads through the Read disc step', async ({ page }) => {
  await page.goto('/rip');
  await expect(page.getByRole('heading', { level: 1, name: 'Rip a disc' })).toBeVisible();
  // By text: the stepper's first step is also a button with the accessible name "Read disc" (its text is "1Read disc").
  await expect(page.locator('button').filter({ hasText: /^Read disc$/ })).toBeVisible();
});

test('tape ingest page loads', async ({ page }) => {
  await page.goto('/tape');
  await expect(page).toHaveURL(/tape-ingest/);
});
