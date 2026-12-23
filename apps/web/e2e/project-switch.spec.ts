import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { expect, test, type Page } from '@playwright/test';

// Changing the project must not leave the previous project's data, selections or drafts on
// screen, where the next click would send them to the wrong project. The second project's
// loads always fail here: that is the worst case, because nothing arrives to replace old data.

const API = process.env.E2E_API_BASE_URL ?? 'http://127.0.0.1:8000';
const PROJECT = process.env.E2E_PROJECT_ID ?? 'proj_1';
const OTHER = 'proj_switch_e2e';
const SITE = 'switch-e2e';
const BRIEF: unknown = JSON.parse(readFileSync(join(__dirname, '..', '..', '..', 'sample_ucpo_website.json'), 'utf-8'));

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ mode: 'default' });

async function offerSecondProject(page: Page): Promise<void> {
  await page.route(/\/projects(\?.*)?$/, async (route) => {
    if (route.request().method() !== 'GET') { await route.fallback(); return; }
    const response = await route.fetch();
    const body = await response.json();
    const own = body.projects.find((p: { project_id: string }) => p.project_id === PROJECT);
    body.projects.push({ ...own, project_id: OTHER, display_name: 'Second project (fictional)' });
    await route.fulfill({ response, json: body });
  });
  await page.route(new RegExp(OTHER), (route) => route.fulfill({ status: 503, json: { detail: 'Second project is unavailable' } }));
}

const projectPicker = (page: Page) => page.getByLabel('Project', { exact: true });

async function openSection(page: Page, name: string): Promise<void> {
  await offerSecondProject(page);
  await page.goto('/agency');
  await projectPicker(page).selectOption(PROJECT);
  await page.getByRole('button', { name, exact: true }).first().click();
}

test.beforeAll(async ({ request }) => {
  const created = await request.post(`${API}/projects`, {
    headers: { 'Idempotency-Key': `switch-e2e-${PROJECT}` },
    data: { display_name: 'Switch E2E (fictional)', project_id: PROJECT, slug: `switch-e2e-${PROJECT}` },
  });
  expect([201, 409]).toContain(created.status());
});

test('A failed load does not show the previous project beside the error', async ({ page }) => {
  await openSection(page, 'Projects');
  const stages = page.getByRole('region', { name: 'Project command center' }).getByRole('listitem');
  await expect(stages.first()).toBeVisible({ timeout: 15_000 });
  await projectPicker(page).selectOption(OTHER);
  await expect(page.getByText('Second project is unavailable').first()).toBeVisible();
  await expect(stages).toHaveCount(0);
});

test('Text typed for one project cannot be saved to another', async ({ page }) => {
  await openSection(page, 'Projects');
  await page.getByLabel('Positioning').fill('Positioning written for the first project');
  await expect(page.getByRole('button', { name: 'Save inputs' })).toBeEnabled();
  await projectPicker(page).selectOption(OTHER);
  await expect(page.getByLabel('Positioning')).toHaveValue('');
  await expect(page.getByRole('button', { name: 'Save inputs' })).toBeDisabled();
});

test('An action previewed in one project cannot be proposed in another', async ({ page }) => {
  // Default autonomy blocks every sandbox action, so the real preview is relabelled as proposable.
  await page.route('**/actions/preview', async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...await response.json(), outcome: 'WOULD_REQUEST_APPROVAL' } });
  });
  await openSection(page, 'Missions');
  await page.getByRole('button', { name: 'Preview effect' }).click();
  const propose = page.getByRole('button', { name: 'Propose', exact: true });
  await expect(propose).toBeEnabled({ timeout: 15_000 });
  await projectPicker(page).selectOption(OTHER);
  await expect(propose).toBeDisabled();
});

test('A selected site does not follow the operator into another project', async ({ page, request }) => {
  const compiled = await request.post(`${API}/ucpo/projects/${PROJECT}/sites`, {
    headers: { 'Idempotency-Key': `switch-e2e-site-${PROJECT}` }, data: { site_id: SITE, brief: BRIEF },
  });
  expect(compiled.ok(), await compiled.text()).toBe(true);
  await openSection(page, 'Website Production');
  // The second project loads and is empty; only the remembered site can fail.
  await page.route(`**/ucpo/projects/${OTHER}/sites`, (route) => route.fulfill({ json: { sites: [] } }));
  await page.getByLabel('Site', { exact: true }).selectOption(SITE);
  const heading = page.getByRole('heading', { name: `Site ${SITE}` });
  await expect(heading).toBeVisible({ timeout: 15_000 });
  await projectPicker(page).selectOption(OTHER);
  await expect(page.getByLabel('Site', { exact: true })).toHaveCount(0);
  await expect(heading).toHaveCount(0);
  await expect(page.getByText('Second project is unavailable')).toHaveCount(0);
  // Coming back starts from the project's own list, not a remembered error.
  await projectPicker(page).selectOption(PROJECT);
  await expect(page.getByLabel('Site', { exact: true })).toBeVisible({ timeout: 15_000 });
});
