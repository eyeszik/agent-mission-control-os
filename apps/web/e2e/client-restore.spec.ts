import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';

// Archiving a client by mistake can be undone, against the real stack: the client is offboarded, archived and restored on
// screen, and is still active when the page is opened again. Needs a backend whose local role is owner or admin; anyone else is
// refused, which the second test proves. All names are fictional.

const API = process.env.E2E_API_BASE_URL ?? 'http://127.0.0.1:8000';
const ADMIN = process.env.E2E_CLIENT_ADMIN === '1';

async function openClients(page: Page) {
  await page.goto('/agency');
  await page.getByRole('navigation', { name: 'Sections' }).getByRole('button', { name: 'Clients', exact: true }).click();
}

async function newClient(page: Page, name: string) {
  await openClients(page);
  await page.getByLabel('Client name').fill(name);
  await page.getByRole('button', { name: 'Add client' }).click();
  const row = page.getByRole('region', { name: 'Clients', exact: true }).getByRole('listitem').filter({ hasText: name });
  await expect(row).toContainText('Active', { timeout: 15_000 });
  await row.getByRole('button', { name: 'Offboarding', exact: true }).click();
  return row;
}

test('An archived client is restored on screen, and a cancelled offboarding is too', async ({ page }) => {
  test.skip(!ADMIN, 'The local user is not an owner or admin in this run');
  const name = `Restore ${Date.now().toString(36)} (fictional)`;
  const row = await newClient(page, name);
  await row.getByRole('button', { name: 'Start offboarding' }).click();
  await row.getByRole('button', { name: `Cancel offboarding (${name})` }).click({ timeout: 15_000 });
  await expect(page.getByText('Offboarding cancelled: new work can start again.')).toBeVisible({ timeout: 15_000 });
  await row.getByRole('button', { name: 'Start offboarding' }).click();
  await row.getByRole('button', { name: 'Archive', exact: true }).click({ timeout: 15_000 });
  const restore = row.getByRole('button', { name: `Restore client (${name})` });
  await expect(restore).toBeVisible({ timeout: 15_000 });
  const { violations } = await new AxeBuilder({ page }).include('[aria-labelledby="clients-title"]').withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']).analyze();
  expect(violations.map((v) => `${v.id}: ${v.nodes[0]?.target.join(' ')}`)).toEqual([]);
  if (process.env.RESTORE_SHOT) await row.screenshot({ path: process.env.RESTORE_SHOT });
  await restore.click();
  await expect(row.getByRole('button', { name: 'Start offboarding' })).toBeVisible({ timeout: 15_000 });
  await openClients(page);
  await expect(row).toContainText('Active', { timeout: 15_000 });
});

test('A restore from an old screen is refused, and the screen then shows the client as it is', async ({ page, request }) => {
  test.skip(!ADMIN, 'The local user is not an owner or admin in this run');
  const name = `Stale ${Date.now().toString(36)} (fictional)`;
  const row = await newClient(page, name);
  await row.getByRole('button', { name: 'Start offboarding' }).click();
  const cancel = row.getByRole('button', { name: `Cancel offboarding (${name})` });
  await expect(cancel).toBeVisible({ timeout: 15_000 });
  const { clients } = (await (await request.get(`${API}/agency-os/clients`)).json()) as { clients: { client_id: string; display_name: string; updated_at: string }[] };
  const seen = clients.find((c) => c.display_name === name);
  const url = `${API}/agency-os/clients/${seen?.client_id}`;
  expect((await request.post(`${url}/restore`, { data: { from_status: 'OFFBOARDING', seen_at: seen?.updated_at } })).status()).toBe(200);
  expect((await request.post(`${url}/offboarding`)).status()).toBe(200);
  await cancel.click();
  await expect(page.getByText('has changed since it was checked')).toBeVisible({ timeout: 15_000 });
  await expect(row).not.toContainText('Active');
  await cancel.click();
  await expect(row).toContainText('Active', { timeout: 15_000 });
});

test('Someone who is not an owner or admin is refused', async ({ request }) => {
  test.skip(ADMIN, 'The local user is an owner or admin in this run');
  const made = await request.post(`${API}/agency-os/clients`, { data: { display_name: `Refused ${Date.now().toString(36)} (fictional)`, notes: '' } });
  const id = (await made.json()).client.client_id as string;
  expect((await request.post(`${API}/agency-os/clients/${id}/restore`, { data: { from_status: 'ARCHIVED', seen_at: 'now' } })).status()).toBe(403);
});
