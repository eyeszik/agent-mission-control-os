import { expect, test } from '@playwright/test';

// The inline stack signs in as an operator, who may not restore a client. An owner's restore, on screen, is proven in
// `e2e-background/client-restore.spec.ts`. All names are fictional.

const API = process.env.E2E_API_BASE_URL ?? 'http://127.0.0.1:8000';

test('Someone who is not an owner or admin is refused', async ({ request }) => {
  const made = await request.post(`${API}/agency-os/clients`, { data: { display_name: `Refused ${Date.now().toString(36)} (fictional)`, notes: '' } });
  const id = (await made.json()).client.client_id as string;
  expect((await request.post(`${API}/agency-os/clients/${id}/restore`, { data: { from_status: 'ARCHIVED', seen_at: 'now' } })).status()).toBe(403);
});
