import { execFileSync } from 'node:child_process';
import { join } from 'node:path';
import { expect, test, type Page } from '@playwright/test';

// Result -> proposal -> review, on the real local stack. The browser is an
// operator: it can record a number and look for improvements, but its number
// waits for an approver and it may not accept a proposal. An approver's side is
// covered by test_measured_improvement.py.

const API = process.env.E2E_API_BASE_URL ?? 'http://127.0.0.1:8000';
const PROJECT = process.env.E2E_PROJECT_ID ?? 'proj_1';

test.beforeAll(async ({ request }) => {
  const res = await request.post(`${API}/projects`, {
    headers: { 'Idempotency-Key': `council-e2e-${PROJECT}` },
    data: { display_name: 'Council E2E (fictional)', project_id: PROJECT, slug: `council-e2e-${PROJECT}` },
  });
  expect([201, 409]).toContain(res.status());
});

async function openResults(page: Page) {
  await page.goto('/mission-control');
  await page.getByRole('group', { name: 'Mission Control mode' }).getByRole('button', { name: 'Projects', exact: true }).click();
  await page.getByRole('region', { name: 'Project Workspace' }).getByRole('combobox', { name: 'Project', exact: true }).selectOption(PROJECT);
  return page.getByRole('region', { name: 'Results & Improvements' });
}

test('a measured drop becomes a proposal that an operator can see but not accept', async ({ page }) => {
  const scope = `site-${Date.now().toString(36)}`;
  const panel = await openResults(page);
  await expect(panel).toContainText('Not measured: nothing has been recorded');

  await panel.getByText('Record a result').click();
  await panel.getByLabel('Measured', { exact: true }).selectOption('qualified_leads');
  await panel.getByLabel('Value').fill('900');
  await panel.getByLabel('Unit').fill('leads');
  await panel.getByLabel('First day').fill('2026-06-01');
  await panel.getByLabel('Last day').fill('2026-06-30');
  await panel.getByLabel('What it covers').fill(scope);
  await panel.getByLabel('Source (report or export)').fill('crm:export-june');
  await panel.getByLabel('What it cannot show').fill('Offline leads are missing');
  await panel.getByRole('button', { name: 'Record', exact: true }).click();
  await expect(panel.getByRole('status')).toContainText('counts once an approver records it');
  await expect(panel).toContainText('Not measured: an approver must confirm qualified_leads');

  execFileSync(process.env.E2E_PYTHON ?? 'python', [join(__dirname, 'support/record_results.py'), PROJECT, scope], { stdio: 'pipe', timeout: 45_000 });
  await panel.getByRole('button', { name: 'Look for improvements' }).click();
  const proposal = panel.getByRole('listitem').filter({ hasText: `Qualified leads went from 60 (2026-05-01/2026-05-31) to 40 (2026-06-01/2026-06-30) for ${scope}.` });
  await expect(proposal).toContainText('not its cause');
  await expect(proposal).toContainText('Revise the campaign');

  const accept = proposal.getByRole('button', { name: 'Accept' });
  await expect(accept).toBeDisabled();
  await proposal.getByLabel('Reason (required)').fill('Looks right to me');
  await accept.click();
  await expect(panel.getByRole('alert')).toContainText('requires an approver role');
  await expect(proposal.getByRole('button', { name: 'Accept' })).toBeVisible();
});
