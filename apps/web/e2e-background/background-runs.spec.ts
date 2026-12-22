import { expect, test, type Page } from '@playwright/test';
import reply from './stand-in-reply.json';

// The API answers a submit and a resume before the worker has done them. These specs prove the
// page waits and shows what the worker produced: real API, real worker, no stubbed responses.

const API = process.env.E2E_API_BASE_URL ?? 'http://127.0.0.1:8000';
const PROJECT = 'proj_1';
const QUEUED_NOTICE = 'Run queued. Its results appear here when the worker finishes it.';

test.beforeAll(async ({ request }) => {
  const res = await request.post(`${API}/projects`, {
    headers: { 'Idempotency-Key': `background-e2e-${PROJECT}` },
    data: { display_name: 'Background E2E (fictional)', project_id: PROJECT, slug: `background-e2e-${PROJECT}` },
  });
  expect([201, 409]).toContain(res.status());
});

async function submitCampaign(page: Page, brand: string): Promise<string> {
  await page.goto('/mission-control');
  await page.getByLabel('Brand name').fill(brand);
  await page.getByLabel('Target audience').fill('Release-gate operators');
  await page.getByLabel(/Goals/).fill('verify background delivery');
  const answered = page.waitForResponse((res) => res.url() === `${API}/agency/runs` && res.request().method() === 'POST');
  await page.getByRole('button', { name: 'Compile Idea Workspace' }).click();
  const run = await (await answered).json();
  // Fails if the stack runs inline, so this suite cannot pass without background mode.
  expect(run.status).toBe('queued');
  await expect(page.getByText(QUEUED_NOTICE)).toBeVisible();
  return run.run_id;
}

const artifact = (page: Page, type: 'spec' | 'document') => page.getByRole('button', { name: new RegExp(`^${type}`, 'i') });

test('a queued campaign shows the result the worker produced', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(String(error)));
  await submitCampaign(page, 'Queued Example Co');

  await expect(artifact(page, 'spec')).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText(QUEUED_NOTICE)).toBeHidden();
  await artifact(page, 'spec').click();
  await expect(page.getByText(reply.positioning_statement).first()).toBeVisible();
  expect(errors).toEqual([]);
});

test('approving a queued campaign shows the delivery the worker made', async ({ page, request }) => {
  const runId = await submitCampaign(page, 'Delivered Example Co');
  await expect(artifact(page, 'spec')).toBeVisible({ timeout: 30_000 });

  const stored = await (await request.get(`${API}/agency/runs/${runId}`)).json();
  expect(stored.approvals).toHaveLength(1);
  const resumed = page.waitForResponse((res) => res.url() === `${API}/agency/runs/${runId}/resume`);
  await page.getByTestId(`mc-release-btn-${stored.approvals[0].approval_id}`).click();
  // The answer to resume carries no delivery: the page has to read the run again to get it.
  expect((await (await resumed).json()).delivery ?? null).toBeNull();

  await expect(artifact(page, 'document')).toBeVisible({ timeout: 30_000 });
  await artifact(page, 'document').click();
  await expect(page.getByText(/"delivered_at"/).first()).toBeVisible();
  const finished = await (await request.get(`${API}/agency/runs/${runId}`)).json();
  expect(finished.status).toBe('completed');
});
