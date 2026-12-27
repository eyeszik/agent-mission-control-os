import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';

// Mission status against the real stack: one screen with what was asked, allowed, done and checked, whose "Open"
// lands on the same project in Mission Control rather than the default one.

const API = process.env.E2E_API_BASE_URL ?? 'http://127.0.0.1:8000';
const PROJECT = process.env.E2E_PROJECT_ID ?? 'proj_1';

test.use({ colorScheme: 'dark', viewport: { width: 1440, height: 900 } });

test.beforeAll(async ({ request }) => {
  const created = await request.post(`${API}/projects`, {
    headers: { 'Idempotency-Key': `mission-status-${PROJECT}` },
    data: { display_name: 'Mission status E2E (fictional)', project_id: PROJECT, slug: `mission-status-${PROJECT}` },
  });
  expect([201, 409]).toContain(created.status());
  const saved = await request.post(`${API}/projects/${PROJECT}/artifacts`, {
    headers: { 'Idempotency-Key': `mission-status-file-${Date.now()}` },
    data: { artifact_type: 'positioning_statement', artifact_key: `mission-status-${Date.now()}`, content_text: 'Fictional positioning.' },
  });
  expect([200, 201]).toContain(saved.status());
});

test('One screen shows the whole mission and what to do next', async ({ page }) => {
  await page.goto('/agency');
  await page.getByLabel('Project', { exact: true }).selectOption(PROJECT);
  await page.getByRole('button', { name: 'See the whole mission' }).click();

  const work = page.getByRole('region', { name: 'Work in this mission' });
  await expect(work).toBeVisible({ timeout: 15_000 });
  for (const name of ['Asked for', 'Allowed', 'Done', 'Checked']) await expect(work.getByRole('columnheader', { name, exact: true })).toBeVisible();
  const row = work.getByRole('row').filter({ hasText: 'mission-status-' }).first();
  await expect(row).toContainText('No check of this version is recorded');
  await expect(page.getByRole('region', { name: 'What to do next' })).toBeVisible();
  await expect(page.getByRole('list', { name: 'History, newest first' }).getByRole('listitem').first()).toBeVisible();

  const results = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze();
  expect(results.violations).toEqual([]);
});

test('A link to Mission Control opens the project it names', async ({ page }) => {
  // Not the default project: the page must ask the server for the one the link names. The server decides on access.
  const asked = page.waitForRequest((r) => r.url().startsWith(`${API}/projects/prj-named-in-link`));
  await page.goto('/mission-control?mode=projects&project=prj-named-in-link');
  await asked;
  await expect(page.getByRole('button', { name: 'Projects', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await page.goto(`/mission-control?mode=projects&project=${PROJECT}`);
  await expect(page.getByRole('region', { name: 'Project Workspace' }).getByRole('combobox')).toHaveValue(PROJECT, { timeout: 15_000 });
});

test('Mission status fits a phone', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/agency');
  await page.getByLabel('Project', { exact: true }).selectOption(PROJECT);
  await page.getByRole('button', { name: 'See the whole mission' }).click();
  await expect(page.getByRole('region', { name: 'Work in this mission' })).toBeVisible({ timeout: 15_000 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});
