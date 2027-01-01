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

function recordAsApprover(...args: string[]) {
  execFileSync(process.env.E2E_PYTHON ?? 'python', [join(__dirname, 'support/record_results.py'), PROJECT, ...args], { stdio: 'pipe', timeout: 45_000 });
}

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

  recordAsApprover(scope);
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

test('a person saves a confirmed result as a figure and replaces it once it is corrected', async ({ page }) => {
  const scope = `kept-${Date.now().toString(36)}`;
  recordAsApprover(scope);
  const panel = await openResults(page);
  const june = `2026-06-01 to 2026-06-30, ${scope}`;
  const figure = panel.getByRole('group', { name: 'Saved figures' }).getByRole('listitem').filter({ hasText: june });
  const save = panel.getByRole('button', { name: `Save as verified figure: Qualified leads: 40 leads, ${june}` });
  await save.click();
  await expect(panel.getByRole('status')).toHaveText('Saved as a verified figure.');
  await expect(figure).toContainText('Qualified leads: 40 leads');
  await expect(figure).toContainText('Verified');
  await expect(save).toHaveCount(0);

  // The number is corrected twice while the page is open, so the button on screen offers a number that no longer holds.
  recordAsApprover(scope, '55');
  await page.reload();
  await openResults(page);
  await expect(figure).toContainText('Measured now: Qualified leads: 55 leads.');
  recordAsApprover(scope, '58');
  await figure.getByRole('button', { name: /^Replace with this figure/ }).click();
  await expect(panel.getByRole('alert')).toContainText('Nothing was saved');
  await expect(figure).toContainText('Measured now: Qualified leads: 58 leads.');

  await figure.getByRole('button', { name: /^Replace with this figure/ }).click();
  await expect(panel.getByRole('status')).toHaveText('Replaced. The new figure is verified.');
  await page.reload();
  await openResults(page);
  await expect(figure).toHaveCount(1);
  await expect(figure).toContainText('Qualified leads: 58 leads');
  await expect(figure).toContainText('Verified');
});

test('a person withdraws a wrong figure, and the reason stays in the project', async ({ page, request }) => {
  const scope = `wrong-${Date.now().toString(36)}`;
  recordAsApprover(scope);
  const panel = await openResults(page);
  const june = `2026-06-01 to 2026-06-30, ${scope}`;
  const figure = panel.getByRole('group', { name: 'Saved figures' }).getByRole('listitem').filter({ hasText: june });
  const save = panel.getByRole('button', { name: `Save as verified figure: Qualified leads: 40 leads, ${june}` });
  await save.click();
  await figure.getByRole('button', { name: `Withdraw: Qualified leads: 40 leads, ${june}` }).click();
  const confirm = figure.getByRole('button', { name: 'Withdraw this figure' });
  await expect(confirm).toBeDisabled();
  const reason = `Counted test forms ${scope}`;
  await figure.getByLabel(/^Why should nobody use this figure/).fill(reason);

  // Someone else withdraws it first: this person is told, and the list is current.
  const { memory } = (await (await request.get(`${API}/projects/${PROJECT}/memory?scope=M5_PERFORMANCE`)).json()) as {
    memory: { memory_id: string; status: string; body: { scope?: string } }[];
  };
  const held = memory.find((record) => record.body.scope === scope && record.status === 'ACTIVE');
  expect((await request.post(`${API}/projects/${PROJECT}/memory/${held?.memory_id}/withdraw`, { data: { reason: 'First' } })).status()).toBe(200);
  await confirm.click();
  await expect(panel.getByRole('alert')).toContainText('Nothing was withdrawn');
  await expect(figure).toHaveCount(0);

  // The number comes back only after the reason was shown and a second press.
  const result = panel.getByRole('group', { name: 'Measurements' }).getByRole('listitem').filter({ hasText: june });
  const again = result.getByRole('button', { name: `Save as verified figure…: Qualified leads: 40 leads, ${june}` });
  await expect(result).toContainText(/withdrew this number on .*: First/);
  await expect(save).toHaveCount(0);
  await again.click();
  await expect(figure).toHaveCount(0);
  await result.getByRole('button', { name: /^Save it anyway/ }).click();
  await expect(panel.getByRole('status')).toHaveText('Saved as a verified figure.');
  await figure.getByRole('button', { name: /^Withdraw: / }).click();
  await figure.getByLabel(/^Why should nobody use this figure/).fill(reason);
  await confirm.click();
  await expect(panel.getByRole('status')).toContainText('Withdrawn.');
  await expect(figure).toHaveCount(0);
  await page.reload();
  await openResults(page);
  await expect(again).toBeVisible();
  await expect(result).toContainText(reason);
  await expect(figure).toHaveCount(0);
  const { history } = (await (await request.get(`${API}/agency-os/projects/${PROJECT}/mission`)).json()) as { history: { text: string }[] };
  expect(history.some((entry) => entry.text.includes(reason))).toBe(true);
});

test('a number withdrawn while the page is open is not saved without saying so', async ({ page, request }) => {
  const scope = `stale-${Date.now().toString(36)}`;
  recordAsApprover(scope);
  const panel = await openResults(page);
  const june = `2026-06-01 to 2026-06-30, ${scope}`;
  const save = panel.getByRole('button', { name: `Save as verified figure: Qualified leads: 40 leads, ${june}` });
  await expect(save).toBeVisible();
  // Someone else saves and withdraws the same number; this page still shows the plain button.
  const { readings } = (await (await request.get(`${API}/projects/${PROJECT}/measurements`)).json()) as {
    readings: { label: string; metric_id: string; window: string; scope: string; value: number; evidence_refs: string[] }[];
  };
  const read = readings.find((r) => r.scope === scope && r.label === 'Qualified leads' && r.window.startsWith('2026-06'));
  if (!read) throw new Error('expected the June reading');
  const saved = await request.post(`${API}/projects/${PROJECT}/memory`, { data: {
    scope: 'M5_PERFORMANCE', authority: 'VERIFIED_EVIDENCE', subject_key: `other.${scope}`, source_refs: read.evidence_refs,
    body: { [read.metric_id]: read.value, window: read.window, scope },
  } });
  expect(saved.status()).toBe(201);
  const { memory } = (await saved.json()) as { memory: { memory_id: string } };
  expect((await request.post(`${API}/projects/${PROJECT}/memory/${memory.memory_id}/withdraw`, { data: { reason: 'Counted twice' } })).status()).toBe(200);
  await save.click();
  await expect(panel.getByRole('alert')).toContainText('Nothing was saved');
  await expect(panel.getByRole('group', { name: 'Measurements' }).getByRole('listitem').filter({ hasText: june })).toContainText('Counted twice');
  await expect(panel.getByRole('group', { name: 'Saved figures' }).getByRole('listitem').filter({ hasText: june })).toHaveCount(0);
});

test('a saved figure is shown as verified until its measurement is corrected', async ({ page, request }) => {
  const scope = `saved-${Date.now().toString(36)}`;
  recordAsApprover(scope);
  const { readings } = (await (await request.get(`${API}/projects/${PROJECT}/measurements`)).json()) as {
    readings: { metric_id: string; window: string; scope: string; value: number; evidence_refs: string[] }[];
  };
  const june = readings.find((r) => r.metric_id === 'acquisition.qualified_leads' && r.scope === scope && r.window === '2026-06-01/2026-06-30');
  const saved = await request.post(`${API}/projects/${PROJECT}/memory`, { data: {
    scope: 'M5_PERFORMANCE', authority: 'VERIFIED_EVIDENCE', subject_key: `leads.${scope}`, source_refs: june?.evidence_refs,
    body: { 'acquisition.qualified_leads': june?.value, window: june?.window, scope },
  } });
  expect(saved.status(), await saved.text()).toBe(201);

  const panel = await openResults(page);
  const figure = panel.getByRole('group', { name: 'Saved figures' }).getByRole('listitem').filter({ hasText: `2026-06-01 to 2026-06-30, ${scope}` });
  await expect(figure).toContainText('Qualified leads: 40 leads');
  await expect(figure).toContainText('Verified');

  recordAsApprover(scope, '55');
  await page.reload();
  await openResults(page);
  await expect(figure).toContainText('Outdated');
  await expect(figure).toContainText('Do not use this figure');
  await expect(figure).not.toContainText('Verified');
});
