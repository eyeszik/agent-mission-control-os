import { execFileSync } from 'node:child_process';
import { join } from 'node:path';
import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';

// The last step from brief to delivery, against the real stack: an approved file is recorded as handed over, the mission
// view says who holds which version, and a mistaken record can be taken back. A second person approves the file through
// the real decision route. All names are fictional.

const API = process.env.E2E_API_BASE_URL ?? 'http://127.0.0.1:8000';
const PROJECT = process.env.E2E_PROJECT_ID ?? 'proj_1';

test.use({ colorScheme: 'dark', viewport: { width: 1440, height: 900 } });

async function open(page: Page, section: string) {
  await page.goto('/agency');
  await page.getByLabel('Project', { exact: true }).selectOption(PROJECT);
  await page.getByRole('navigation', { name: 'Sections' }).getByRole('button', { name: section, exact: true }).click();
}

test('An approved file is recorded as handed over, and a mistake is taken back', async ({ page, request }) => {
  const stamp = Date.now();
  const key = `handover-${stamp}`;
  const post = (path: string, data: object) => request.post(`${API}${path}`, { headers: { 'Idempotency-Key': `e2e-${stamp}-${Math.random()}` }, data });
  expect([201, 409]).toContain((await post('/projects', { display_name: 'Handover E2E (fictional)', project_id: PROJECT, slug: `handover-${PROJECT}` })).status());
  const made = await post(`/projects/${PROJECT}/artifacts`, { artifact_key: key, artifact_type: 'positioning_statement', content_text: 'For first homes (fictional).' });
  expect(made.status()).toBe(201);
  const file = (await made.json()).artifact.artifact_id as string;

  await open(page, 'Deliverables');
  const vault = page.getByRole('region', { name: 'Deliverable vault' });
  const row = vault.getByRole('row').filter({ hasText: key });
  await expect(row).toContainText('Not yet', { timeout: 15_000 });
  await expect(row.getByRole('button', { name: /handover/i })).toHaveCount(0);

  const asked = await post(`/foundry/projects/${PROJECT}/artifacts/${file}/approval`, { mission_id: `ws-v1-${file.slice(-80)}` });
  expect(asked.status(), await asked.text()).toBe(201);
  const approvalId = (await asked.json()).approval.approval_id as string;
  execFileSync(process.env.E2E_PYTHON ?? 'python', [join(__dirname, 'support/approve.py'), PROJECT, approvalId], { stdio: 'pipe', timeout: 45_000 });

  await open(page, 'Deliverables');
  await row.getByRole('button', { name: `Record handover of ${key}` }).click();
  const panel = vault.getByRole('region', { name: `Handover of ${key}` });
  await panel.getByLabel('Who received it?').fill('Halden (fictional)');
  await panel.getByRole('button', { name: 'Record that version 1 was handed over' }).click();
  await expect(panel.getByRole('listitem')).toContainText('Version 1 to Halden (fictional)', { timeout: 15_000 });
  await expect(row).toContainText('Version 1 to Halden (fictional)');
  const { violations } = await new AxeBuilder({ page }).include('[aria-labelledby="vault-title"]').withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']).analyze();
  expect(violations.map((v) => `${v.id}: ${v.nodes[0]?.target.join(' ')}`)).toEqual([]);
  if (process.env.HANDOVER_SHOT) await panel.screenshot({ path: process.env.HANDOVER_SHOT });

  await panel.getByRole('button', { name: 'Recorded by mistake (version 1 to Halden (fictional))' }).click();
  await expect(panel.getByRole('listitem')).toHaveCount(0, { timeout: 15_000 });
  await expect(row).toContainText('Not yet');
  await open(page, 'Mission status');
  const history = page.getByRole('list', { name: 'History, newest first' });
  await expect(history).toContainText('Handover record taken back: Halden (fictional)', { timeout: 15_000 });
  await expect(history).toContainText('Handed over to Halden (fictional)');
});
