import { execFileSync, spawn, type ChildProcess } from 'node:child_process';
import { join, resolve } from 'node:path';
import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Locator, type Page } from '@playwright/test';

// Failure -> evidence -> decision -> stored decision, on real repairs made by the real controller (support/seed_repairs.py).
// The stack's own person is an operator, who may read but not decide. A second API on the same database answers as an
// owner, and the browser's API calls are sent there, so every decision below is a real one, made by a real role check.

const API = process.env.E2E_API_BASE_URL ?? 'http://127.0.0.1:8000';
const OWNER_API = process.env.E2E_OWNER_API_BASE_URL ?? 'http://127.0.0.1:8011';
const PROJECT = process.env.E2E_PROJECT_ID ?? 'proj_1';
const PYTHON = process.env.E2E_PYTHON ?? 'python';
const ROOT = resolve(__dirname, '../../..');
const tag = Date.now().toString(36);
const names = ['approve', 'reject', 'stale', 'raced', 'dropped', 'offline', 'lost', 'blocked'] as const;
type Name = (typeof names)[number];
const check = (name: Name): string => `${name}_${tag}`;

let owner: ChildProcess;
let jobs: Record<string, string>;

const seed = (...args: string[]): string =>
  execFileSync(PYTHON, [join(__dirname, 'support/seed_repairs.py'), ...args], { encoding: 'utf-8', stdio: ['ignore', 'pipe', 'pipe'], timeout: 90_000 });

test.beforeAll(async ({ request }) => {
  test.setTimeout(150_000);
  const created = await request.post(`${API}/projects`, {
    headers: { 'Idempotency-Key': `council-e2e-${PROJECT}` },
    data: { display_name: 'Council E2E (fictional)', project_id: PROJECT, slug: `council-e2e-${PROJECT}` },
  });
  expect([201, 409]).toContain(created.status());
  jobs = JSON.parse(seed('make', PROJECT, ...names.map(check)).trim().split('\n').at(-1) ?? '{}');
  owner = spawn(PYTHON, ['-m', 'uvicorn', 'services.langgraph.app.main:app', '--host', '127.0.0.1', '--port', new URL(OWNER_API).port], {
    cwd: ROOT, stdio: 'ignore',
    env: { ...process.env, AMC_ENV: 'local', AMC_DATABASE_BACKEND: 'sqlite', AMC_AUTH_MODE: 'local', AMC_LOCAL_USER_ID: 'e2e-owner',
      AMC_LOCAL_TENANT_ID: 'tenant_1', AMC_LOCAL_PROJECT_IDS: PROJECT, AMC_LOCAL_ROLE: 'owner', AMC_CORS_ALLOWED_ORIGINS: process.env.E2E_BASE_URL ?? 'http://127.0.0.1:3000' },
  });
  await expect.poll(async () => (await request.get(`${OWNER_API}/health`).catch(() => null))?.status() ?? 0, { timeout: 40_000 }).toBe(200);
});

test.afterAll(() => { owner?.kill(); });

const asOwner = (page: Page): Promise<unknown> =>
  page.route(`${API}/**`, (route) => route.continue({ url: route.request().url().replace(API, OWNER_API) }));

async function open(page: Page, name: Name): Promise<Locator> {
  await page.goto(`/repairs?project=${PROJECT}&repair=${jobs[check(name)]}`);
  const detail = page.getByRole('article', { name: `Repair for test_${check(name)}` });
  await expect(detail).toBeVisible();
  return detail.getByRole('region', { name: 'Your decision' });
}

async function decide(decision: Locator, verb: 'Approve' | 'Reject'): Promise<void> {
  await decision.getByRole('button', { name: `${verb} repair` }).click();
  await decision.getByRole('button', { name: verb === 'Approve' ? 'Confirm approval' : 'Confirm rejection' }).click();
}

const stored = async (page: Page, name: Name): Promise<{ decision: string | null; status: string }> =>
  (await (await page.request.get(`${OWNER_API}/projects/${PROJECT}/repairs/${jobs[check(name)]}`)).json()).approval;

test('a repair is found, read, approved by keyboard, and stays approved after a reload', async ({ page }) => {
  await asOwner(page);
  await page.goto('/agency');
  await page.getByRole('combobox', { name: 'Project', exact: true }).selectOption(PROJECT);
  await page.getByRole('navigation').getByRole('button', { name: 'Repair Center' }).click();
  await page.getByLabel('Search repairs').fill(`approve_${tag}`);
  const list = page.getByRole('list', { name: 'Repairs, decisions first' });
  await expect(list.getByRole('button')).toHaveCount(1);
  await list.getByRole('button').click();
  const detail = page.getByRole('article', { name: `Repair for test_${check('approve')}` });
  for (const text of ['AssertionError: -1 != 5', 'Independent re-run', 'return a + b', 'The change has not been merged, deployed or run in CI.']) {
    await expect(detail.getByText(text).first()).toBeVisible();
  }
  expect((await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa']).analyze()).violations).toEqual([]);

  const decision = detail.getByRole('region', { name: 'Your decision' });
  await decision.getByRole('button', { name: 'Approve repair' }).focus();
  await page.keyboard.press('Enter');
  const confirm = decision.getByRole('group', { name: /^Approve the repair for/ });
  await expect(confirm).toContainText('It does not edit, merge or deploy anything');
  await page.keyboard.press('Escape'); // changes nothing, and returns to where the person was
  await expect(decision.getByRole('button', { name: 'Approve repair' })).toBeFocused();
  expect((await stored(page, 'approve')).status).toBe('pending');

  await page.keyboard.press('Enter');
  await page.keyboard.press('Tab');
  await page.keyboard.press('Enter');
  await expect(decision).toContainText('Repair approved by e2e-owner');
  await expect(decision).toContainText('Execution has not started');
  expect(await stored(page, 'approve')).toMatchObject({ status: 'resolved', decision: 'approve' });
  await expect(await open(page, 'approve')).toContainText('Repair approved by e2e-owner');
});

test('the approvals inbox opens the exact repair, which can be rejected once', async ({ page }) => {
  await asOwner(page);
  let sent = 0;
  page.on('request', (r) => { if (r.method() === 'POST' && r.url().endsWith('/decide')) sent += 1; });
  const artifact = (await (await page.request.get(`${OWNER_API}/projects/${PROJECT}/repairs/${jobs[check('reject')]}`)).json()).artifact_id;
  const listed = page.waitForResponse((r) => /\/approvals(\?|$)/.test(r.url()) && r.request().method() === 'GET');
  await page.goto('/agency');
  await page.getByRole('navigation').getByRole('button', { name: 'Approvals' }).click();
  const inbox: { subject_type: string; subject_ref: string }[] = Object.values(await (await listed).json()).flat() as never;
  const row = inbox.filter((a) => a.subject_type === 'REPAIR_CANDIDATE').findIndex((a) => a.subject_ref === artifact);
  expect(row).toBeGreaterThanOrEqual(0);
  await page.getByRole('button', { name: 'Review in Repair Center' }).nth(row).click();
  const decision = page.getByRole('article', { name: `Repair for test_${check('reject')}` }).getByRole('region', { name: 'Your decision' });
  await decision.getByRole('button', { name: 'Reject repair' }).click();
  await decision.getByRole('button', { name: 'Confirm rejection' }).dblclick();
  await expect(decision).toContainText('Repair rejected by e2e-owner');
  await expect(decision).toContainText('Nothing was changed');
  expect(sent).toBe(1);
});

test('Mission Control sends a repair to the Repair Center instead of deciding it without its evidence', async ({ page }) => {
  await asOwner(page);
  const repair = await (await page.request.get(`${OWNER_API}/projects/${PROJECT}/repairs/${jobs[check('lost')]}`)).json();
  await page.goto('/mission-control');
  // The waiting approvals of every project are listed there as soon as any run is open.
  await page.waitForFunction(() => '__amcRunStore' in window);
  await page.evaluate(() => (window as unknown as { __amcRunStore: { setState: (s: object) => void } }).__amcRunStore.setState({ activeRunId: 'run-open-in-e2e' }));
  const review = page.locator(`a[href*="${repair.artifact_id}"]`);
  await expect(review).toHaveText('Review in Repair Center');
  await expect(page.getByTestId(`mc-release-btn-${repair.approval.approval_id}`)).toHaveCount(0);
  await review.click();
  await expect(page.getByRole('article', { name: `Repair for test_${check('lost')}` })).toBeVisible();
});

test('a link from an approval opens its repair even when the list does not include it', async ({ page }) => {
  await asOwner(page);
  const { artifact_id: artifact, job_id: job } = await (await page.request.get(`${OWNER_API}/projects/${PROJECT}/repairs/${jobs[check('offline')]}`)).json();
  await page.route(`${API}/projects/${PROJECT}/repairs`, async (route) => {
    const answer = await route.fetch({ url: `${OWNER_API}/projects/${PROJECT}/repairs` });
    const queue = await answer.json();
    await route.fulfill({ response: answer, json: { ...queue, items: queue.items.filter((i: { job_id: string }) => i.job_id !== job) } });
  });
  await page.goto(`/repairs?project=${PROJECT}&repair=${artifact}`);
  const decision = page.getByRole('article', { name: `Repair for test_${check('offline')}` }).getByRole('region', { name: 'Your decision' });
  await expect(decision.getByRole('button', { name: 'Approve repair' })).toBeVisible();
});

test('a proposal replaced during the review is not approved', async ({ page }) => {
  await asOwner(page);
  const decision = await open(page, 'stale');
  seed('supersede', PROJECT, jobs[check('stale')]);
  await decide(decision, 'Approve');
  await expect(decision.getByRole('alert')).toContainText('Your decision was not recorded. The proposal changed since this review began.');
  expect((await stored(page, 'stale')).decision).toBeNull();
  await decision.getByRole('button', { name: 'Show the current status' }).click();
  await expect(decision).toContainText('This proposal was replaced');
});

test('someone else deciding first is reported as theirs', async ({ page }) => {
  await asOwner(page);
  const decision = await open(page, 'raced');
  const { approval_id: id } = (await (await page.request.get(`${OWNER_API}/projects/${PROJECT}/repairs/${jobs[check('raced')]}`)).json()).approval;
  const first = await page.request.post(`${OWNER_API}/approvals/${id}/decide`, { headers: { 'Idempotency-Key': `raced-${tag}` }, data: { decision: 'reject' } });
  expect(first.status()).toBe(200);
  await decide(decision, 'Approve');
  await expect(decision.getByRole('alert')).toContainText('already rejected this repair');
  expect((await stored(page, 'raced')).decision).toBe('reject');
});

test('a lost answer is settled by reading the record, and an unread one is never called a success', async ({ page }) => {
  await asOwner(page);
  const dropped = await open(page, 'dropped');
  await page.route('**/approvals/*/decide', async (route) => { // stored by the server, but the browser never hears back
    await route.fetch({ url: route.request().url().replace(API, OWNER_API) });
    await route.abort();
  });
  await decide(dropped, 'Approve');
  await expect(dropped).toContainText('Repair approved by e2e-owner');

  const offline = await open(page, 'offline');
  await page.unroute('**/approvals/*/decide');
  await page.route(`${API}/**`, (route) => route.abort());
  await decide(offline, 'Approve');
  await expect(offline.getByRole('alert')).toContainText('Decision could not be confirmed');
  await expect(offline.getByRole('button', { name: 'Approve repair' })).toHaveCount(0);
  await page.unroute(`${API}/**`);
  await asOwner(page);
  await offline.getByRole('button', { name: 'Check status' }).click();
  await expect(offline.getByRole('alert')).toContainText('No decision is recorded yet');
  await offline.getByRole('button', { name: 'Send the approval again' }).click();
  await expect(offline).toContainText('Repair approved by e2e-owner');
});

test('missing evidence cannot be approved, a stopped repair offers nothing, and an operator can only read', async ({ page }) => {
  const operator = await open(page, 'lost');
  if ((await (await page.request.get(`${API}/projects/${PROJECT}/repairs/${jobs[check('lost')]}`)).json()).may_decide.reject === false) {
    await expect(operator).toContainText('You can read this repair but not decide it');
    await expect(operator.getByRole('button')).toHaveCount(0);
  }
  await asOwner(page);
  const lost = await open(page, 'lost');
  await expect(lost).toContainText('Evidence unavailable');
  await expect(lost.getByRole('button', { name: 'Approve repair' })).toHaveCount(0);
  await expect(lost.getByRole('button', { name: 'Reject repair' })).toBeVisible();
  await expect(await open(page, 'blocked')).toContainText('There is nothing to decide');
  await expect(page.getByText('Nothing is authorized to write a repair')).toBeVisible();
});

test('a CI failure is listed with its run, and closes when CI passes', async ({ page }) => {
  const read = (colour: 'red' | 'green'): { failing: string[]; passing_again: string[] } => JSON.parse(seed('ci', PROJECT, tag, colour).trim().split('\n').at(-1) ?? '{}');
  const failing = read('red').failing;
  expect(failing).toHaveLength(2); // the test one job named, and the job that named none
  await asOwner(page);
  await page.goto(`/repairs?project=${PROJECT}`);
  await page.getByLabel('Show', { exact: true }).selectOption('ci');
  await page.getByLabel('Search repairs').fill(`test_ci_${tag}`);
  await page.getByRole('list', { name: 'Repairs, decisions first' }).getByRole('button').click();
  const detail = page.getByRole('article', { name: `test_ci_${tag}.py` });
  await expect(detail.getByText('Failing in CI', { exact: true })).toBeVisible();
  await expect(detail.getByRole('link', { name: /^Run 7 on GitHub/ })).toHaveAttribute('href', 'https://github.com/acme/site/actions/runs/7');
  await expect(detail.getByText(`python -m pytest services/langgraph/tests/test_ci_${tag}.py -q`)).toBeVisible();
  await expect(detail.getByRole('region', { name: 'Your decision' })).toContainText('There is nothing to decide');
  expect((await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa']).analyze()).violations).toEqual([]);

  expect(read('green').passing_again.sort()).toEqual([...failing].sort());
  await page.getByRole('button', { name: 'Refresh' }).click();
  await expect(detail.getByText('Passing again', { exact: true })).toBeVisible();
  await expect(detail.getByText('Closed because run 8 passed.')).toBeVisible();
});

test('on a phone the list and the detail take turns, and nothing scrolls sideways', async ({ page }) => {
  await asOwner(page);
  await page.setViewportSize({ width: 320, height: 700 });
  await page.goto(`/repairs?project=${PROJECT}`);
  const item = page.getByRole('list', { name: 'Repairs, decisions first' }).getByRole('button').filter({ hasText: `test_${check('blocked')}` }).first();
  await item.click();
  await expect(page.getByRole('heading', { level: 2, name: /^Failure in/ })).toBeFocused();
  await expect(item).toBeHidden();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  await page.getByRole('button', { name: 'All repairs' }).click();
  await expect(item).toBeFocused();
});
