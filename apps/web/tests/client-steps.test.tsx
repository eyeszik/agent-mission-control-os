import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { ClientSchema } from '@amc/shared';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ClientSteps, stepThenReload } from '../components/agency/views/ClientsView';
import { restoreClient } from '../lib/api/agencyOs';

const recorded = JSON.parse(readFileSync(join(__dirname, '../../../packages/shared/tests/fixtures/ace12.json'), 'utf-8'));
const row = ClientSchema.parse(recorded.client);
const steps = (status: typeof row.status) => renderToStaticMarkup(<ClientSteps client={{ ...row, status }} busy={false} onRun={() => undefined} />);

afterEach(() => vi.unstubAllGlobals());

describe('the steps that change whether new work may start for a client', () => {
  it('offers a way back from offboarding and from the archive, and only then', () => {
    expect(steps('ACTIVE')).toContain('Start offboarding');
    expect(steps('ACTIVE')).not.toMatch(/Restore|Cancel/);
    expect(steps('OFFBOARDING')).toContain('Cancel offboarding');
    expect(steps('OFFBOARDING')).toContain('Archive');
    expect(steps('ARCHIVED')).toContain('Restore client');
    expect(steps('ARCHIVED')).not.toContain('Archive<');
  });

  it('sends the status that was on screen, and when it was set', async () => {
    let sent: { url: string; body: unknown } | undefined;
    vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
      sent = { url: String(url), body: JSON.parse(String(init.body)) };
      return new Response(JSON.stringify({ client: row }), { status: 200, headers: { 'Content-Type': 'application/json' } });
    });
    await restoreClient('c/1', 'ARCHIVED', row.updated_at);
    expect(sent?.url).toMatch(/\/agency-os\/clients\/c%2F1\/restore$/);
    expect(sent?.body).toEqual({ from_status: 'ARCHIVED', seen_at: row.updated_at });
  });

  it('shows the client again after a refusal, and still reports the refusal', async () => {
    const reload = vi.fn();
    await expect(stepThenReload(() => Promise.reject(new Error('has changed')), reload)).rejects.toThrow('has changed');
    expect(reload).toHaveBeenCalledOnce();
  });
});
