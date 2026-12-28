import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';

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

  await saved.getByRole('button', { name: 'Edit details' }).click();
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

// Each of these uses its own wording, because a brief is stored once per wording.
async function openBuilder(page: Page) {
  await page.goto('/agency');
  await page.getByLabel('Project', { exact: true }).selectOption(PROJECT);
  await page.getByRole('navigation', { name: 'Sections' }).getByRole('button', { name: 'Missions', exact: true }).click();
  return page.getByRole('region', { name: 'Mission builder' });
}

async function previewBrief(page: Page, text: string) {
  const builder = await openBuilder(page);
  await builder.getByLabel('Brief', { exact: true }).fill(text);
  await builder.getByRole('button', { name: 'Preview plan' }).click();
  await expect(builder.getByLabel('Business name')).toBeVisible({ timeout: 15_000 });
  return builder;
}

test('Typed details survive a reload', async ({ page }) => {
  const text = 'Build a website for the reload check (fictional).';
  let builder = await previewBrief(page, text);
  await builder.getByLabel('Business name').fill('Typed before the reload');
  await page.waitForTimeout(1500); // longer than the autosave delay
  await openBuilder(page);
  builder = page.getByRole('region', { name: 'Mission builder' });
  await expect(builder.getByLabel('Brief', { exact: true })).toHaveValue(text);
  await builder.getByRole('button', { name: 'Preview plan' }).click();
  await expect(builder.getByLabel('Business name'), 'details typed before the reload').toHaveValue('Typed before the reload');
});

test('Editing a saved brief does not throw away unsaved typing', async ({ page, request }) => {
  const kept = await request.post(`${API}/agency-os/projects/${PROJECT}/briefs`, {
    headers: { 'Idempotency-Key': `briefs-e2e-edit-${Date.now()}` }, data: { brief: 'Build a website for the edit check (fictional).' },
  });
  expect(kept.ok()).toBe(true);
  const builder = await openBuilder(page);
  const box = builder.getByLabel('Brief', { exact: true });
  await box.fill('A long brief nobody has saved yet');
  await page.getByRole('region', { name: 'Saved briefs' }).getByRole('button', { name: /^Edit (brief|details)$/ }).first().click();
  await expect(box).not.toHaveValue('A long brief nobody has saved yet');
  await expect(builder.getByRole('button', { name: 'Put back what I was writing' }), 'a way back to the unsaved brief').toBeVisible();
  await builder.getByRole('button', { name: 'Put back what I was writing' }).click();
  await expect(box).toHaveValue('A long brief nobody has saved yet');
  await page.getByRole('region', { name: 'Saved briefs' }).getByRole('button', { name: 'Edit details' }).first().click();
  await expect(box, 'the same brief can be edited again').not.toHaveValue('A long brief nobody has saved yet');
});

test('Details another person saved are not replaced, and the way on is shown', async ({ page, request }) => {
  const text = `Build a website for the conflict check ${Date.now()} (fictional).`;
  const builder = await previewBrief(page, text);
  await builder.getByLabel('Business name').fill('Mine');
  const theirs = await request.post(`${API}/agency-os/projects/${PROJECT}/briefs`, {
    headers: { 'Idempotency-Key': `briefs-e2e-conflict-${Date.now()}` }, data: { brief: text, details: { business_name: 'Theirs' } },
  });
  expect(theirs.ok()).toBe(true);
  await builder.getByRole('button', { name: 'Save to project' }).click();
  await expect(builder.getByRole('alert').filter({ hasText: 'saved with other details' }), 'the save is refused').toBeVisible({ timeout: 15_000 });
  await expect(builder.getByLabel('Business name')).toHaveValue('Mine');
  await page.getByRole('region', { name: 'Saved briefs' }).getByRole('listitem').filter({ hasText: text }).first().getByRole('button', { name: 'Edit details' }).click();
  await builder.getByRole('button', { name: 'Preview plan' }).click();
  await expect(builder.getByLabel('Business name')).toHaveValue('Theirs');
  await builder.getByLabel('Business name').fill('Agreed');
  await builder.getByRole('button', { name: 'Save to project' }).click();
  await expect(builder.getByText('Brief saved to the project (version 2)')).toBeVisible({ timeout: 15_000 });
});

test('What is typed is not listed as missing, and a refused web address says why', async ({ page }) => {
  const builder = await previewBrief(page, 'Build a website for the wording check (fictional).');
  await builder.getByLabel('Business name').fill('Halden & Fen (fictional)');
  await expect(builder.getByText('Not stated: business name'), 'a name that has been typed').toHaveCount(0);
  await builder.getByLabel('Current web address').fill('halden.example');
  await builder.getByRole('button', { name: 'Save to project' }).click();
  await expect(builder.getByRole('alert')).toContainText('must be a plain http(s) address');
});

test('Finished work is linked to its brief, and a newer version asks for another look', async ({ page, request }) => {
  const post = (path: string, data: object) => request.post(`${API}${path}`, { headers: { 'Idempotency-Key': `briefs-e2e-work-${Date.now()}-${Math.random()}` }, data });
  const text = `Write our brand strategy for the link check ${Date.now()} (fictional).`;
  const key = `link-check-${Date.now()}`;
  const made = await post(`/projects/${PROJECT}/artifacts`, { artifact_key: key, artifact_type: 'positioning_statement', content_text: 'For first homes (fictional).' });
  expect(made.status()).toBe(201);
  const file = (await made.json()).artifact.artifact_id as string;
  expect((await post(`/agency-os/projects/${PROJECT}/briefs`, { brief: text })).ok()).toBe(true);

  await openBuilder(page);
  const row = page.getByRole('region', { name: 'Saved briefs' }).getByRole('listitem').filter({ hasText: text }).first();
  await row.getByRole('button', { name: `Link to this brief (${key})` }).click();
  await expect(row.getByText(`Linked ${key} version 1`)).toBeVisible({ timeout: 15_000 });
  await expect(row.getByRole('button', { name: `Unlink ${key}` })).toBeVisible();

  const revised = await request.post(`${API}/projects/${PROJECT}/artifacts/${file}/revisions`, { headers: { 'Idempotency-Key': `briefs-e2e-rev-${Date.now()}` }, data: { expected_version: 1, content_text: 'Changed (fictional).' } });
  expect(revised.ok()).toBe(true);
  await openBuilder(page);
  await expect(row.getByText('A newer version exists. Check it still answers this brief.')).toBeVisible({ timeout: 15_000 });
  const { violations } = await new AxeBuilder({ page }).include('[aria-labelledby="saved-briefs-title"]').withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']).analyze();
  expect(violations.map((v) => `${v.id}: ${v.nodes[0]?.target.join(' ')}`)).toEqual([]);
  await row.getByRole('button', { name: `Link version 2 of ${key}` }).click();
  await expect(row.getByText('A newer version exists')).toHaveCount(0, { timeout: 15_000 });
});
