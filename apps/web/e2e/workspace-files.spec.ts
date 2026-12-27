import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';

// A07 on the real local stack: a stored artifact is written into the workspace,
// reopened, and exported as a labelled working copy. The approved package stays
// unavailable, because nobody else approved the file (the browser is one
// operator). Approval by a second person is covered by test_workspace_projection.py.

const API = process.env.E2E_API_BASE_URL ?? 'http://127.0.0.1:8000';
const PROJECT = process.env.E2E_PROJECT_ID ?? 'proj_1';

test('a stored file is written, reopened and exported, but not delivered without approval', async ({ page, request }) => {
  const created = await request.post(`${API}/projects`, {
    headers: { 'Idempotency-Key': `council-e2e-${PROJECT}` },
    data: { display_name: 'Council E2E (fictional)', project_id: PROJECT, slug: `council-e2e-${PROJECT}` },
  });
  expect([201, 409]).toContain(created.status());
  const key = `workspace-${Date.now().toString(36)}`;
  const stored = await request.post(`${API}/projects/${PROJECT}/artifacts`, {
    data: { artifact_key: key, artifact_type: 'design_brief', content_text: `Brief ${key}`, v2: { mime_type: 'text/plain' } },
  });
  expect(stored.status()).toBe(201);

  await page.goto('/mission-control');
  await page.getByRole('group', { name: 'Mission Control mode' }).getByRole('button', { name: 'Projects', exact: true }).click();
  const panel = page.getByRole('region', { name: 'Project Workspace' });
  await panel.getByRole('combobox', { name: 'Project', exact: true }).selectOption(PROJECT);

  const path = `06_design/${key}.txt`;
  const row = panel.getByRole('listitem').filter({ has: page.getByRole('button', { name: `Download ${path}` }) });
  await expect(row).toContainText('not written to the workspace yet');
  await panel.getByRole('button', { name: 'Write files to workspace' }).click();
  await expect(panel.getByRole('status')).toContainText('written');
  await expect(row).not.toContainText('not written to the workspace yet');
  await expect(row).toContainText('no release approval for this version');

  await row.getByRole('button', { name: `Preview ${path}` }).click();
  await expect(panel.getByRole('figure')).toContainText(`Brief ${key}`);

  const download = page.waitForEvent('download');
  await panel.getByRole('button', { name: 'Download working copy' }).click();
  expect((await download).suggestedFilename()).toBe('project-working.zip');
  await expect(panel.getByRole('status')).toContainText('It is not a delivery');

  // A package type with context pages says what it holds, and the same app reads it back without bringing the pages in.
  await panel.getByLabel('Package type').selectOption({ label: 'Brand environment' });
  await expect(panel.getByText('This type holds every file of the project, with context files for people and AI tools.')).toBeVisible();
  const typed = page.waitForEvent('download');
  await panel.getByRole('button', { name: 'Download working copy' }).click();
  const file = await typed;
  expect(file.suggestedFilename()).toBe('project-working-brand_environment.zip');
  await panel.getByLabel('Package file').setInputFiles(await file.path());
  await expect(panel.getByText(/context pages for people and AI tools\. They summarise these files and are not brought in/)).toBeVisible();
  const { violations } = await new AxeBuilder({ page }).include('#package-type-holds').include('section[aria-label="Package contents"]').analyze();
  expect(violations.map((v) => v.id)).toEqual([]);

  const refused = await request.post(`${API}/projects/${PROJECT}/workspace/package`, { data: { scope: 'approved' } });
  if (refused.ok()) expect((await refused.body()).includes(Buffer.from(`${key}.txt`))).toBe(false);
  else expect(refused.status()).toBe(409);
});
