import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';

// Automation-only and research-only briefs on /agency against the real local stack: each is recognised,
// saved, handed to Projects without asking for a brand, and can be worked on there. Nothing is sent,
// scheduled or looked up. Must sort after saved-briefs.spec.ts, which expects no saved brief yet.
// All names are fictional.

const API = process.env.E2E_API_BASE_URL ?? 'http://127.0.0.1:8000';
const PROJECT = process.env.E2E_PROJECT_ID ?? 'proj_1';
const RUN = Date.now();

test.use({ colorScheme: 'dark', viewport: { width: 1440, height: 900 } });

test.beforeAll(async ({ request }) => {
  const res = await request.post(`${API}/projects`, {
    headers: { 'Idempotency-Key': `work-e2e-${PROJECT}` },
    data: { display_name: 'Work E2E (fictional)', project_id: PROJECT, slug: `work-e2e-${PROJECT}` },
  });
  expect([201, 409]).toContain(res.status());
});

async function saveAndOpen(page: Page, brief: string, owner: string) {
  await page.goto('/agency');
  await page.getByLabel('Project', { exact: true }).selectOption(PROJECT);
  await page.getByRole('navigation', { name: 'Sections' }).getByRole('button', { name: 'Missions', exact: true }).click();
  const builder = page.getByRole('region', { name: 'Mission builder' });
  await builder.getByLabel('Brief', { exact: true }).fill(brief);
  await builder.getByRole('button', { name: 'Preview plan' }).click();
  await expect(builder.getByText('Ready to save to the project', { exact: true })).toBeVisible({ timeout: 15_000 });
  await expect(builder.getByText('This project has no brand yet')).toHaveCount(0);
  await builder.getByRole('button', { name: 'Save to project' }).click();
  await expect(builder.getByText(/^Brief saved to the project \(version \d+\)$/)).toBeVisible({ timeout: 15_000 });
  await page.getByRole('region', { name: 'Saved briefs' }).getByRole('listitem').filter({ hasText: brief }).first()
    .getByRole('button', { name: `Open ${owner}` }).click();
}

async function check(page: Page, card: string) {
  const { violations } = await new AxeBuilder({ page }).include(`[aria-labelledby="${card}-title"]`)
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']).analyze();
  expect(violations.map((v) => `${v.id}: ${v.nodes[0]?.target.join(' ')}`)).toEqual([]);
  await page.setViewportSize({ width: 390, height: 844 });
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(1);
}

test('A research brief is answered with a reviewed source and written up', async ({ page, request }) => {
  const question = `Which studios nearby offer classes, check ${RUN}?`;
  await saveAndOpen(page, `Research our competitors, check ${RUN}`, 'Projects: Research');
  const card = page.getByRole('region', { name: 'Research', exact: true });
  await card.getByLabel('Question', { exact: true }).fill(question);
  await card.getByRole('button', { name: 'Add question' }).click();
  const row = card.getByRole('listitem').filter({ hasText: question });
  await expect(row.getByText('Not answered yet')).toBeVisible({ timeout: 15_000 });

  await card.getByLabel('Question to answer').selectOption({ label: question });
  await card.getByLabel('Where it is from').fill(`https://example.com/${RUN}`);
  await card.getByLabel('What it says').fill('Too short.');
  await card.getByRole('button', { name: 'Add source' }).click();
  await expect(card.getByRole('alert')).toContainText('full sentence of six words', { timeout: 15_000 });
  await card.getByLabel('What it says').fill(`Four studios in the area offer weekly evening classes, says listing ${RUN}.`);
  await card.getByLabel('May we use it?').selectOption('LICENSED');
  await card.getByRole('button', { name: 'Add source' }).click();
  await expect(row.getByText('Source not verified yet')).toBeVisible({ timeout: 15_000 });
  // CI runs as an operator, who may add a source but not decide on it.
  const me = await (await request.get(`${API}/agency-os/me`)).json() as { can: { decide_approvals: boolean } };
  const accept = card.getByRole('button', { name: `Accept https://example.com/${RUN}` });
  if (me.can.decide_approvals) {
    await accept.click();
    await expect(row.getByText('Answered by a verified source')).toBeVisible({ timeout: 15_000 });
  } else {
    await expect(card.getByText('Ask an approver to review these; your role cannot.')).toBeVisible();
    await expect(accept).toHaveCount(0);
  }

  await card.getByLabel('Findings').fill('Four studios offer evening classes (fictional).');
  await card.getByRole('button', { name: 'Save findings' }).click();
  await expect(card.getByText(/^Findings saved to the project \(version \d+\)$/)).toBeVisible({ timeout: 15_000 });
  await check(page, 'research');
});

test('An automation brief becomes a written plan and starts nothing', async ({ page, request }) => {
  const jobs = async () => (await request.get(`${API}/projects/${PROJECT}/calendar/entries`)).json();
  const before = await jobs();
  await saveAndOpen(page, `Automate our invoice reminders, check ${RUN}`, 'Projects: Automation plan');
  const card = page.getByRole('region', { name: 'Automation plan', exact: true });
  await card.getByLabel('What starts it').fill('An invoice is seven days late');
  await card.getByLabel('Steps, in order').fill('Draft a reminder\nWait for approval');
  await card.getByRole('button', { name: 'Save plan' }).click();
  await expect(card.getByText(/^Automation plan saved \(version \d+\)\. Nothing was started\.$/)).toBeVisible({ timeout: 15_000 });
  const held = card.getByText(/^This project has a plan \(version \d+\)/);
  await expect(held).toBeVisible({ timeout: 15_000 });
  const next = Number(/version (\d+)/.exec(await held.innerText())?.[1]) + 1;
  await card.getByLabel('What starts it').fill('An invoice is ten days late');
  await card.getByLabel('Steps, in order').fill('Draft a reminder');
  await card.getByRole('button', { name: 'Save plan' }).click();
  await expect(card.getByText(`Automation plan saved (version ${next}). Nothing was started.`), 'a changed plan is a new version').toBeVisible({ timeout: 15_000 });
  expect(await jobs()).toEqual(before);
  await check(page, 'automation-plan');
});
