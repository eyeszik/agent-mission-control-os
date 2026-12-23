import { execFileSync } from 'node:child_process';
import { join } from 'node:path';
import { expect, test, type Page } from '@playwright/test';

// Publish -> withdraw -> withdrawn, on the real local stack. A second process
// publishes a dry run into the same database (a writer and a reviewer are two
// people; the browser is one operator), then the browser takes it down using
// the keyboard only. What a failed or unanswered withdrawal looks like is
// covered by tests/published-posts.test.tsx and test_publication_withdrawal.py.

const API = process.env.E2E_API_BASE_URL ?? 'http://127.0.0.1:8000';
const PROJECT = process.env.E2E_PROJECT_ID ?? 'proj_1';

test.beforeAll(async ({ request }) => {
  const res = await request.post(`${API}/projects`, {
    headers: { 'Idempotency-Key': `council-e2e-${PROJECT}` },
    data: { display_name: 'Council E2E (fictional)', project_id: PROJECT, slug: `council-e2e-${PROJECT}` },
  });
  expect([201, 409]).toContain(res.status());
});

async function openProject(page: Page): Promise<void> {
  await page.goto('/mission-control');
  await page.getByRole('group', { name: 'Mission Control mode' }).getByRole('button', { name: 'Projects', exact: true }).click();
  await page.getByRole('region', { name: 'Project Workspace' }).getByRole('combobox', { name: 'Project', exact: true }).selectOption(PROJECT);
}

test('a published post is withdrawn from the content calendar', async ({ page }) => {
  const atom = `Withdraw E2E ${Date.now().toString(36)}`;
  const title = `${atom} — social_post for linkedin`; // the title the app gives the item
  execFileSync(process.env.E2E_PYTHON ?? 'python', [join(__dirname, 'support/publish_dry_run.py'), PROJECT, atom], { stdio: 'pipe', timeout: 45_000 });

  await openProject(page);
  const post = page.getByRole('region', { name: 'Published posts' }).getByRole('listitem').filter({ hasText: title });
  await expect(post.getByRole('status')).toHaveText('Dry run: nothing is public');

  const open = post.getByRole('button', { name: `Withdraw ${title} from linkedin` });
  await open.focus();
  await page.keyboard.press('Enter');
  const form = post.getByRole('form', { name: `Withdraw ${title} from linkedin` });
  await expect(form).toContainText('Nothing was public');
  const reason = form.getByLabel('Reason (required)');
  await expect(reason).toBeFocused();
  await expect(form.getByRole('button', { name: 'Withdraw from linkedin' })).toBeDisabled();

  // Escape changes nothing and leaves the post where it was.
  await page.keyboard.press('Escape');
  await expect(form).toBeHidden();
  await expect(post.getByRole('status')).toHaveText('Dry run: nothing is public');

  await open.click();
  await reason.fill('The price was wrong');
  await page.keyboard.press('Tab');
  await page.keyboard.press('Enter');
  await expect(post.getByRole('status')).toHaveText('Withdrawn (dry run, nothing was public)');
  await expect(post).toBeFocused();
  await expect(post.getByRole('button')).toHaveCount(0);

  await openProject(page);
  await expect(post.getByRole('status')).toHaveText('Withdrawn (dry run, nothing was public)');
});
