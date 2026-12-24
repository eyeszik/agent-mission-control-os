import { expect, test } from '@playwright/test';

// A real package leaves the app and comes back through the browser. The local
// principal is limited to one project, so the older version is brought back
// beside the newer one. Another project, tenant and storage are covered by
// test_package_import.py.

const API = process.env.E2E_API_BASE_URL ?? 'http://127.0.0.1:8000';
const PROJECT = process.env.E2E_PROJECT_ID ?? 'proj_1';

test('a package is checked, brought back in, and a damaged one is refused', async ({ page, request }) => {
  const created = await request.post(`${API}/projects`, {
    headers: { 'Idempotency-Key': `council-e2e-${PROJECT}` },
    data: { display_name: 'Council E2E (fictional)', project_id: PROJECT, slug: `council-e2e-${PROJECT}` },
  });
  expect([201, 409]).toContain(created.status());
  const key = `portable-${Date.now().toString(36)}`;
  const stored = await request.post(`${API}/projects/${PROJECT}/artifacts`, {
    data: { artifact_key: key, artifact_type: 'design_brief', content_text: `First ${key}`, v2: { mime_type: 'text/plain' } },
  });
  expect(stored.status()).toBe(201);
  const { artifact } = await stored.json();
  const exported = await request.post(`${API}/projects/${PROJECT}/workspace/package`, { data: { scope: 'working' } });
  expect(exported.status()).toBe(200);
  const buffer = await exported.body();
  const revised = await request.post(`${API}/projects/${PROJECT}/artifacts/${artifact.artifact_id}/revisions`, {
    data: { expected_version: 1, content_text: `Second ${key}` },
  });
  expect(revised.status()).toBe(200);

  await page.goto('/mission-control');
  await page.getByRole('group', { name: 'Mission Control mode' }).getByRole('button', { name: 'Projects', exact: true }).click();
  const panel = page.getByRole('region', { name: 'Project Workspace' });
  await panel.getByRole('combobox', { name: 'Project', exact: true }).selectOption(PROJECT);

  const choose = async (body: Buffer) => {
    const chooser = page.waitForEvent('filechooser');
    await panel.getByRole('button', { name: 'Bring in a package' }).click();
    await (await chooser).setFiles({ name: 'project-working.zip', mimeType: 'application/zip', buffer: body });
  };
  await choose(buffer.subarray(0, Math.floor(buffer.length / 2)));
  await expect(panel.getByRole('alert')).toContainText('not a readable zip package');

  await choose(buffer);
  const plan = panel.getByRole('region', { name: 'Package contents' });
  await expect(plan.getByRole('listitem').filter({ hasText: `06_design/${key}.txt` })).toContainText('another version of it is already here');
  await plan.getByRole('button', { name: /^Add \d+ files? to this project$/ }).click();
  await expect(panel.getByRole('status')).toContainText('None is approved here yet');

  const row = panel.getByRole('listitem').filter({ has: page.getByRole('button', { name: new RegExp(`^Preview 06_design/import-[0-9a-f]{16}-${key}`) }) });
  await expect(row).toContainText('no release approval for this version');
  await expect(row).toContainText('When it was brought in: another version of it is already here');
  await row.getByRole('button', { name: /^Preview/ }).click();
  await expect(panel.getByRole('figure')).toContainText(`First ${key}`);

  await choose(buffer);
  await expect(plan.getByRole('listitem').filter({ hasText: `06_design/${key}.txt` })).toContainText('already in this project');

  // Once the imported copy is changed here, the check must say so instead of "everything is already here".
  const { artifacts } = await (await request.get(`${API}/projects/${PROJECT}/workspace`)).json();
  const mine = artifacts.find((file: { artifact_key: string }) => file.artifact_key.startsWith('import-') && file.artifact_key.endsWith(key));
  const changed = await request.post(`${API}/projects/${PROJECT}/artifacts/${mine.artifact_id}/revisions`, {
    data: { expected_version: mine.version, content_text: `Mine ${key}` },
  });
  expect(changed.status()).toBe(200);
  await choose(buffer);
  await expect(plan.getByRole('listitem').filter({ hasText: `06_design/${key}.txt` })).toContainText('your version stays');
  await expect(plan).toContainText(/Nothing to add: \d+ files? you changed here stays? as/);
  await expect(plan).not.toContainText('Everything in this package is already here');

  // The person who decides sees the same warning, on the screen where they decide.
  await row.getByRole('button', { name: /^Ask for approval/ }).click();
  await expect(panel.getByRole('status')).toContainText('Approval requested');
  await page.goto('/agency');
  await page.getByRole('navigation', { name: 'Sections' }).getByRole('button', { name: 'Approvals', exact: true }).click();
  const asked = page.getByRole('listitem').filter({ hasText: mine.artifact_id });
  await expect(asked).toContainText('Release this exact file version');
  await expect(asked).toContainText('File brought in from another project');
  await expect(asked).toContainText('When it was brought in: another version of it is already here');
});
