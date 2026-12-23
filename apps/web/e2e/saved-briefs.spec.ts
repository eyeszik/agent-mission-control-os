import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';

// A website brief on /agency → Missions against the real local stack: it is recognised as a website
// (not as the logo it mentions), saved to the project, still there after a reload with its details,
// handed to Website Production, and its framework proposal is recorded only when a person confirms it.
//
// It confirms framework tasks, so it needs a plan; framework.spec.ts needs a project without one, so
// this file must sort after it. All names are fictional.

const API = process.env.E2E_API_BASE_URL ?? 'http://127.0.0.1:8000';
const PROJECT = process.env.E2E_PROJECT_ID ?? 'proj_1';
const BRIEF = 'Build a website for our pottery studio with our logo.';

test.use({ colorScheme: 'dark', viewport: { width: 1440, height: 900 } });

test.beforeAll(async ({ request }) => {
  const res = await request.post(`${API}/projects`, {
    headers: { 'Idempotency-Key': `briefs-e2e-${PROJECT}` },
    data: { display_name: 'Briefs E2E (fictional)', project_id: PROJECT, slug: `briefs-e2e-${PROJECT}` },
  });
  expect([201, 409]).toContain(res.status());
  // Returns the existing plan when framework.spec.ts already made one.
  const plan = await request.post(`${API}/agency-framework/plans`, {
    headers: { 'Idempotency-Key': `briefs-e2e-plan-${PROJECT}` }, data: { project_id: PROJECT },
  });
  expect(plan.ok()).toBe(true);
});

test('A website brief is saved, resumed after a reload and handed to its owner', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  const open = async () => {
    await page.goto('/agency');
    await page.getByLabel('Project', { exact: true }).selectOption(PROJECT);
    await page.getByRole('navigation', { name: 'Sections' }).getByRole('button', { name: 'Missions', exact: true }).click();
  };
  const builder = page.getByRole('region', { name: 'Mission builder' });
  const saved = page.getByRole('region', { name: 'Saved briefs' });

  await open();
  await expect(saved.getByText('No saved briefs yet')).toBeVisible({ timeout: 15_000 });
  await builder.getByLabel('Brief', { exact: true }).fill(BRIEF);
  await builder.getByRole('button', { name: 'Preview plan' }).click();
  await expect(builder.getByText('Ready to save to the project', { exact: true })).toBeVisible({ timeout: 15_000 });
  await expect(builder.getByRole('button', { name: 'Launch local work' })).toHaveCount(0);
  await builder.getByLabel('Business name').fill('Halden & Fen (fictional)');
  await builder.getByLabel('Objectives').fill('More studio visits');
  await builder.getByRole('button', { name: 'Save to project' }).click();
  await expect(builder.getByText('Brief saved to the project (version 1)')).toBeVisible({ timeout: 15_000 });

  await page.reload();
  await open();
  await expect(saved.getByText(BRIEF)).toBeVisible({ timeout: 15_000 });
  await expect(saved.getByText('Not stated: business name')).toHaveCount(0);
  await expect(saved.getByText('Not answered yet')).toHaveCount(3);

  const confirm = saved.getByRole('button', { name: /^Mark \d+ tasks required for Website, UX\/UI & Conversion Architecture$/ });
  await confirm.click();
  await expect(saved.getByText(/^AGM-10: \d+ task\(s\) marked required$/)).toBeVisible({ timeout: 20_000 });
  await expect(confirm).toHaveCount(0);

  await saved.getByRole('button', { name: 'Edit brief' }).click();
  await expect(builder.getByLabel('Brief', { exact: true })).toHaveValue(BRIEF);
  await builder.getByRole('button', { name: 'Preview plan' }).click();
  await expect(builder.getByLabel('Business name')).toHaveValue('Halden & Fen (fictional)');

  const { violations } = await new AxeBuilder({ page }).include('[aria-labelledby="saved-briefs-title"]').include('[aria-labelledby="mission-builder-title"]')
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']).analyze();
  expect(violations.map((v) => `${v.id}: ${v.nodes[0]?.target.join(' ')}`)).toEqual([]);

  await page.setViewportSize({ width: 390, height: 844 });
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(1);
  await saved.getByRole('button', { name: 'Open Website Production' }).click();
  await expect(page.getByRole('heading', { name: 'Site from an approved brand' })).toBeVisible({ timeout: 15_000 });
  expect(errors).toEqual([]);
});
