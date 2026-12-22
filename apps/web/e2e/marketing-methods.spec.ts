import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';

// Marketing Methods (/agency) against the real local stack. The CI stack has no
// pinned upstream archive, so this also proves the page says so instead of
// claiming a procedure was applied. Identity approval, roles and tenant refusal
// are covered by services/langgraph/tests/test_marketing_*.py.

const API = process.env.E2E_API_BASE_URL ?? 'http://127.0.0.1:8000';
const PROJECT = process.env.E2E_PROJECT_ID ?? 'proj_1';
const WCAG_TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'];
const TASK = 'Run customer interviews and synthesize the research into personas and jobs to be done.';

test.use({ colorScheme: 'dark', viewport: { width: 1440, height: 900 } });

async function expectNoAxeViolations(page: Page, state: string) {
  const { violations } = await new AxeBuilder({ page }).withTags(WCAG_TAGS).analyze();
  const found = violations.map((v) => `${v.id} [${v.impact}] ${v.nodes.slice(0, 3).map((n) => n.target.join(' ')).join(' | ')}`);
  expect(found, `axe violations in: ${state}`).toEqual([]);
}

test.beforeAll(async ({ request }) => {
  const res = await request.post(`${API}/projects`, {
    headers: { 'Idempotency-Key': `marketing-e2e-${PROJECT}` },
    data: { display_name: 'Marketing E2E (fictional)', project_id: PROJECT, slug: `marketing-e2e-${PROJECT}` },
  });
  expect([201, 409]).toContain(res.status());
});

test('Marketing Methods: preview, save a brief, reopen it', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  await page.goto('/agency');
  await page.getByLabel('Project', { exact: true }).selectOption(PROJECT);
  await page.getByRole('navigation', { name: 'Sections' }).getByRole('button', { name: 'Marketing Methods' }).click();
  await expect(page.getByText('Procedure text is not configured on this server')).toBeVisible();

  await page.getByLabel('Role').selectOption('market_researcher');
  await page.getByLabel('Objective').fill('What time is it in Lisbon?');
  await page.getByRole('button', { name: 'Preview match' }).click();
  await expect(page.getByText('No marketing method matches this.')).toBeVisible();

  await page.getByLabel('Objective').fill(TASK);
  await page.getByRole('button', { name: 'Preview match' }).click();
  await expect(page.getByText('These methods match the objective.')).toBeVisible();
  await page.getByRole('button', { name: 'Create brief' }).click();
  await expect(page.getByText('Procedure not loaded').first()).toBeVisible();
  await expect(page.getByRole('button', { name: new RegExp(TASK.slice(0, 40)) })).toHaveAttribute('aria-pressed', 'true');

  await page.getByLabel('Filter methods').fill('copywriting');
  await expect(page.getByText('1 of 53 methods')).toBeVisible();
  await expectNoAxeViolations(page, 'brief open and catalog filtered');

  await page.setViewportSize({ width: 320, height: 800 });
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
  expect(errors).toEqual([]);
});

test('A saved brief can guide a campaign run, and the result says what happened', async ({ page, request }) => {
  const res = await request.post(`${API}/projects/${PROJECT}/marketing/briefs`, {
    headers: { 'Idempotency-Key': `marketing-run-brief-${PROJECT}` },
    data: { role_id: 'brand_strategist', objective: 'Apply behavioural principles to our positioning.', method_ids: ['marketing-psychology'] },
  });
  expect(res.status()).toBe(201);

  await page.goto('/mission-control');
  await page.getByRole('checkbox', { name: /marketing-psychology/ }).check();
  await page.getByLabel('Brand name').fill('Marketing E2E run');
  await page.getByLabel('Target audience').fill('Operators');
  await page.getByRole('button', { name: 'Compile Idea Workspace' }).click();
  // The CI stack has no upstream archive, so the run must say the procedure was not used.
  await expect(page.getByRole('status', { name: 'Method guidance' }))
    .toContainText('brand strategy: marketing-psychology — not used: procedure text not configured', { timeout: 30_000 });
});
