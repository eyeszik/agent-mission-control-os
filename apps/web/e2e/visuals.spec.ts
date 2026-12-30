import AxeBuilder from '@axe-core/playwright';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { expect, test, type Page } from '@playwright/test';

// Visual Compiler (ACE x AVIC) in the Agency shell against the real local stack: a brief is
// compiled into a project, rendered by the API host's isolated Chromium and evaluated; an edit
// made against a version someone else has since changed is refused (409) and the latest version
// is loaded; a valid edit is applied; approval is requested. On a host where the renderer is
// unavailable the view must say so instead of pretending; both outcomes are asserted honestly.
// The second-person approval and local release are covered by services/langgraph/tests/test_avic_api.py.

const API = process.env.E2E_API_BASE_URL ?? 'http://127.0.0.1:8000';
const PROJECT = process.env.E2E_PROJECT_ID ?? 'proj_1';
const SAMPLE = JSON.parse(readFileSync(join(__dirname, '..', '..', '..', 'sample_avic_request.json'), 'utf-8'));
const FREQUENCY = JSON.parse(readFileSync(join(__dirname, '..', '..', '..', 'sample_frequency_request.json'), 'utf-8'));
const ASSET = SAMPLE.requirement.asset_id as string;
const WCAG_TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'];

test.use({ colorScheme: 'dark', viewport: { width: 1440, height: 900 } });
test.describe.configure({ mode: 'serial' });

async function expectNoAxeViolations(page: Page, state: string) {
  const { violations } = await new AxeBuilder({ page }).withTags(WCAG_TAGS).analyze();
  expect(violations.map((v) => `${v.id} ${v.nodes.slice(0, 3).map((n) => n.target.join(' ')).join(' | ')}`), state).toEqual([]);
}

async function openVisuals(page: Page, { phone = false } = {}) {
  await page.goto('/agency');
  await page.getByLabel('Project', { exact: true }).selectOption(PROJECT);
  if (phone) await page.getByRole('button', { name: 'Open navigation' }).click();
  await page.getByRole('button', { name: 'Visual Compiler' }).first().click();
}

test.beforeAll(async ({ request }) => {
  const res = await request.post(`${API}/projects`, {
    headers: { 'Idempotency-Key': `avic-e2e-${PROJECT}` },
    data: { display_name: 'AVIC E2E (fictional)', project_id: PROJECT, slug: `avic-e2e-${PROJECT}` },
  });
  expect([201, 409]).toContain(res.status());
});

test('Compile intake explains disabled actions and passes axe', async ({ page }) => {
  await openVisuals(page);
  await expect(page.getByRole('heading', { name: 'Compile a visual' })).toBeVisible({ timeout: 15_000 });
  await expect(page.getByRole('button', { name: 'Compile', exact: true })).toBeDisabled();
  await expect(page.getByText(/Paste an AssetRequirement JSON/)).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Capabilities' })).toBeVisible();
  await expectNoAxeViolations(page, 'empty intake');
});

test('Compile explains pending and failed capability checks', async ({ page }) => {
  // Hold the response explicitly; machine speed cannot hide the loading state.
  let release: () => void = () => {};
  const pending = new Promise<void>((resolve) => { release = resolve; });
  await page.route('**/avic/capabilities', async (route) => {
    await pending;
    await route.fulfill({ status: 503, contentType: 'application/json', body: '{"detail":"Test-only capability outage"}' });
  });
  try {
    await openVisuals(page);
    await page.getByLabel('AssetRequirement (JSON)').fill(JSON.stringify(SAMPLE.requirement));
    const compile = page.getByRole('button', { name: 'Compile', exact: true });
    const reason = page.locator('#avic-compile-blocked');
    await expect(compile).toBeDisabled();
    await expect(compile).toHaveAttribute('aria-describedby', 'avic-compile-blocked');
    await expect(reason).toHaveCount(1);
    await expect(reason).toHaveText('Checking the API host for a renderer…');
    release();
    await expect(reason).toContainText("Could not read the API host's capabilities:");
    await expect(compile).toBeDisabled();
  } finally {
    release();
  }
});

test('Compile, refuse a stale edit, apply a current one, request approval', async ({ page, request }) => {
  // Four real Chromium renders plus a two-step stale-edit sequence. Each phase
  // runs inside test.step and every wait is bounded well below the test budget:
  // a phase that stalls then names itself in the report instead of consuming
  // the whole timeout and leaving "which step?" to be guessed from a duration.
  test.setTimeout(420_000);
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(String(e)));

  await test.step('open the visual compiler', async () => {
    await openVisuals(page);
    await page.getByLabel('AssetRequirement (JSON)').fill(JSON.stringify(SAMPLE.requirement));
  });

  const unavailable = page.getByText(/Renderer unavailable on the API host/);
  const compile = page.getByRole('button', { name: 'Compile', exact: true });
  await test.step('compile, or state honestly that the renderer is unavailable', async () => {
    // Visibility precedes capability resolution. Wait for an actionable result,
    // while keeping unexpected disabled states diagnostic and bounded.
    await expect.poll(async () => (await compile.isEnabled()) || (await unavailable.isVisible()),
      { timeout: 30_000, message: 'Compile must become ready or explain renderer unavailability' }).toBe(true);
    if (await unavailable.isVisible()) {
      // A host without the renderer must say so rather than pretend; that is a
      // success for this branch, not an early exit that hides a failure.
      await expect(compile).toBeDisabled();
      test.skip(true, 'renderer unavailable on this host: the honest-refusal branch is asserted');
      return;
    }
    // A disabled Compile is a statement about the host, and the note next to it
    // is that statement. Waiting for the click to time out hides the sentence
    // the page was already showing; read it and fail with it.
    if (!(await compile.isEnabled())) {
      // Collect every channel the panel uses to say why, so the failure line
      // carries the state rather than pointing at it: the described-by target,
      // any note on screen, the runner's own status line, and the intake values
      // the reason is derived from.
      const describedBy = await compile.getAttribute('aria-describedby');
      const note = describedBy
        ? await page.locator(`#${describedBy}`).textContent().catch(() => null)
        : await page.getByTestId('avic-compile-blocked').textContent().catch(() => null);
      const notes = (await page.getByRole('note').allTextContents().catch(() => [])).join(' / ');
      const status = (await page.getByRole('status').allTextContents().catch(() => [])).slice(0, 3).join(' / ');
      const requirement = await page.getByLabel('AssetRequirement (JSON)').inputValue();
      throw new Error(
        `Compile is disabled. describedBy=${describedBy ?? 'none'}; note=${note ?? 'none'}; ` +
        `notes on page=${notes || 'none'}; status=${status || 'none'}; ` +
        `requirement filled=${requirement.length > 0}`,
      );
    }
    await compile.click();
    await expect(page.getByRole('heading', { name: `Asset ${ASSET}` })).toBeVisible({ timeout: 120_000 });
  });

  await test.step('the compiled asset renders and evaluates', async () => {
    await expect(page.getByRole('img', { name: new RegExp(`Rendered preview of ${ASSET}`) })).toBeVisible({ timeout: 60_000 });
    await expect(page.getByRole('heading', { name: 'Independent evaluation' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Recompile from scene' })).toBeDisabled();
    await expectNoAxeViolations(page, 'compiled asset');
  });

  await test.step('a stale edit is refused, then a current one applies', async () => {
    // Someone else changes the asset after this page loaded it.
    const base = `${API}/avic/projects/${PROJECT}/assets/${ASSET}`;
    const view = await (await request.get(base)).json();
    const other = await request.post(`${base}/edits`, {
      headers: { 'Idempotency-Key': `avic-e2e-other-${Date.now()}` },
      data: { op: 'recolor', args: { object_id: 'motif-ring-inner', palette_key: 'fog', field: 'stroke' }, base_svg_sha256: view.svg_sha256 },
    });
    expect(other.status()).toBe(200);

    await page.getByLabel('Object').selectOption('motif-ring-inner');
    await page.getByLabel('Palette colour').selectOption('paper');
    await page.getByLabel('Paint').selectOption('stroke');
    await page.getByRole('button', { name: 'Apply edit' }).click();
    await expect(page.getByText(/changed after you opened it/)).toBeVisible({ timeout: 60_000 });

    await page.getByRole('button', { name: 'Apply edit' }).click();
    await expect(page.getByText(/Applied: 1 change/)).toBeVisible({ timeout: 120_000 });
  });

  await test.step('approval is requested and release stays blocked', async () => {
    await page.getByRole('button', { name: 'Request approval' }).click();
    await expect(page.getByText(/Approval requested/)).toBeVisible({ timeout: 60_000 });
    await expect(page.getByRole('button', { name: 'Release locally' })).toBeDisabled();
    await expectNoAxeViolations(page, 'after edit and approval request');
    expect(errors).toEqual([]);
  });
});

test('Holds its layout at phone width', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 800 });
  await openVisuals(page, { phone: true });
  await expect(page.getByRole('heading', { name: 'Compile a visual' })).toBeVisible({ timeout: 15_000 });
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(1);
});

test('A rejected compile names the failed check, and a missing preview does not blame the host', async ({ page }) => {
  const asset = `**/avic/projects/${PROJECT}/assets/${ASSET}`;
  const probe = await page.request.get(`${API}/avic/projects/${PROJECT}/assets/${ASSET}`);
  test.skip(!probe.ok(), 'no compiled asset on this host: the renderer is unavailable');
  // What the API returns after a render crash: every stage except the preview, which is therefore stale.
  const crashed = await probe.json();
  delete crashed.stages.preview;
  crashed.consistency = { consistent: false, stale: ['preview'] };
  await page.route(asset, (route) => route.fulfill({ json: crashed }));
  await page.route(`**/avic/projects/${PROJECT}/assets`, (route) => (route.request().method() === 'POST'
    ? route.fulfill({ status: 201, json: { asset_id: ASSET, status: 'REJECTED', reasons: ['contrast:FAIL'] } })
    : route.fallback()));
  await openVisuals(page);
  await expect(page.getByText('No preview')).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText(/renderer was unavailable/)).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Recompile from scene' })).toBeEnabled();
  await page.getByLabel('AssetRequirement (JSON)').fill(JSON.stringify(SAMPLE.requirement));
  await page.getByRole('button', { name: 'Compile', exact: true }).click();
  await expect(page.getByText('REJECTED: contrast:FAIL')).toBeVisible();
});

test('Switching project never leaves the previous project\'s asset on screen', async ({ page }) => {
  const probe = await page.request.get(`${API}/avic/projects/${PROJECT}/assets/${ASSET}`);
  test.skip(!probe.ok(), 'no compiled asset on this host: the renderer is unavailable');
  const OTHER = 'proj_other_e2e';
  await page.route(/\/projects(\?.*)?$/, async (route) => {
    if (route.request().method() !== 'GET') { await route.fallback(); return; }
    const response = await route.fetch();
    const body = await response.json();
    const own = body.projects.find((p: { project_id: string }) => p.project_id === PROJECT);
    body.projects.push({ ...own, project_id: OTHER, display_name: 'Other project (fictional)' });
    await route.fulfill({ response, json: body });
  });
  await page.route(`**/avic/projects/${OTHER}/assets`, (route) => route.fulfill({ json: { assets: [] } }));
  await page.route(`**/avic/projects/${OTHER}/assets/*`, (route) => route.fulfill({ status: 404, json: { detail: 'Asset not found in this project' } }));
  await openVisuals(page);
  await page.getByLabel('Asset', { exact: true }).selectOption(ASSET);
  const heading = page.getByRole('heading', { name: `Asset ${ASSET}` });
  await expect(heading).toBeVisible({ timeout: 15_000 });
  await page.getByLabel('Project', { exact: true }).selectOption(OTHER);
  await expect(heading).toHaveCount(0);
  await expect(page.getByRole('heading', { name: 'Compile a visual' })).toBeVisible();
  await expect(page.getByText(/Asset not found/)).toHaveCount(0);
});

test('FREQUENCY: change one parameter, compare, trace a letter, rebuild and download the package', async ({ page, request }) => {
  // Six real 2400x3600 renders. Every wait is bounded below the budget.
  test.setTimeout(420_000);
  const base = `${API}/avic/projects/${PROJECT}/assets`;
  await openVisuals(page);
  const compile = page.getByRole('button', { name: 'Compile', exact: true });
  await page.getByLabel('AssetRequirement (JSON)').fill(JSON.stringify(FREQUENCY.requirement));
  const unavailable = page.getByText(/Renderer unavailable on the API host/);
  await expect.poll(async () => (await compile.isEnabled()) || (await unavailable.isVisible()), { timeout: 30_000 }).toBe(true);
  test.skip(await unavailable.isVisible(), 'renderer unavailable on this host');

  await test.step('create the poster', async () => {
    await page.getByLabel('Style profile').selectOption(FREQUENCY.style_profile);
    await compile.click();
    await expect(page.getByRole('heading', { name: 'Asset frequency', exact: true })).toBeVisible({ timeout: 120_000 });
    await expect(page.getByRole('heading', { name: 'Change one parameter' })).toBeVisible({ timeout: 30_000 });
    await expectNoAxeViolations(page, 'construction');
  });

  await test.step('refused values name their reason and cannot be sent', async () => {
    const save = page.getByRole('button', { name: 'Save as new version' });
    await expect(page.getByTestId('avic-change-blocked')).toHaveText('This is the current value.');
    await page.getByLabel('Parameter', { exact: true }).selectOption('amplitude');
    await page.getByLabel('Value', { exact: true }).fill('60');
    await expect(page.getByTestId('avic-change-blocked')).toContainText('The brief fixes this value');
    await expect(save).toBeDisabled();
    await page.getByLabel('Parameter', { exact: true }).selectOption('cycles');
    await page.getByLabel('Value', { exact: true }).selectOption('9');
    await page.getByLabel(/^Lock frequency/).check();
    await expect(page.getByTestId('avic-change-blocked')).toContainText('locked');
    await page.getByLabel(/^Lock frequency/).uncheck();
    await page.getByRole('button', { name: 'Reset' }).click();
    await expect(page.getByLabel('Value', { exact: true })).toHaveValue('6');
  });

  await test.step('look at the effect, then save two alternatives', async () => {
    await page.getByLabel('Value', { exact: true }).selectOption('9');
    await page.getByRole('button', { name: 'Show effect' }).focus();
    await page.keyboard.press('Enter');
    await expect(page.getByTestId('avic-comparison')).toContainText('Only the declared change', { timeout: 30_000 });
    await expect(page.getByTestId('avic-comparison')).toContainText('Not rendered');
    expect((await request.get(`${base}/frequency-9`)).status()).toBe(404);
    for (const cycles of ['9', '12']) {
      await page.getByLabel('Asset', { exact: true }).selectOption('frequency');
      await expect(page.getByRole('heading', { name: 'Asset frequency', exact: true })).toBeVisible();
      await page.getByLabel('Value', { exact: true }).selectOption(cycles);
      await page.getByLabel('Alternative name').fill(`frequency-${cycles}`);
      await page.getByRole('button', { name: 'Save as alternative' }).click();
      await expect(page.getByRole('heading', { name: `Asset frequency-${cycles}`, exact: true })).toBeVisible({ timeout: 90_000 });
    }
  });

  await test.step('compare the renders and trace a letter to the brief', async () => {
    await page.getByLabel('Asset', { exact: true }).selectOption('frequency');
    await page.getByLabel('Compare with').selectOption('frequency-9');
    await page.getByRole('button', { name: 'Compare', exact: true }).click();
    await expect(page.getByTestId('avic-comparison')).toContainText(/cycles: 6 → 9/, { timeout: 60_000 });
    await expect(page.getByTestId('avic-comparison')).toContainText('Unchanged');
    await page.getByLabel('Part', { exact: true }).selectOption('letter-3-e');
    await expect(page.getByTestId('avic-region')).toContainText('Asked for in the brief');
    await expect(page.getByTestId('avic-region')).toContainText('R-TXT-0');
  });

  await test.step('rebuild, then download the verified package', async () => {
    const download = page.getByRole('button', { name: 'Download package' });
    await expect(download).toBeDisabled();
    await page.getByRole('button', { name: 'Rebuild independently' }).click();
    await expect(page.getByText('Rebuilt independently and verified.')).toBeVisible({ timeout: 90_000 });
    await expect(download).toBeEnabled({ timeout: 90_000 });
    const [file] = await Promise.all([page.waitForEvent('download', { timeout: 60_000 }), download.click()]);
    expect(file.suggestedFilename()).toBe('frequency.zip');
    await expectNoAxeViolations(page, 'rebuilt construction');
    await page.setViewportSize({ width: 375, height: 800 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(1);
  });
});
