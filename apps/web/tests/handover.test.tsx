import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { DeliverableSchema, type Deliverable } from '@amc/shared';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { HandoverPanel, HandoverSummary } from '../components/agency/views/HandoverPanel';
import { recordHandover, takeBackHandover } from '../lib/api/agencyOs';

const recorded = JSON.parse(readFileSync(join(__dirname, '../../../packages/shared/tests/fixtures/ace12.json'), 'utf-8'));
const file = DeliverableSchema.parse(recorded.deliverable);
const [row] = file.handover.records;
const summary = (d: Deliverable) => renderToStaticMarkup(<HandoverSummary deliverable={d} />);
const panel = (d: Deliverable) => renderToStaticMarkup(<HandoverPanel projectId="p1" deliverable={d} onChanged={() => undefined} onClose={() => undefined} />);

afterEach(() => vi.unstubAllGlobals());

describe('recording that an approved file was handed over', () => {
  it('says which version the receiver holds, and when a newer one has not reached them', () => {
    expect(summary(file)).toContain('to The client (fictional)');
    expect(summary(file)).not.toContain('has not been handed over');
    expect(summary({ ...file, version: 2 })).toContain('Version 2 has not been handed over');
  });

  it('says what is missing only when the file is otherwise ready', () => {
    const none = { ...file, handover: { ready: false, blocked_by: ['RIGHTS_MISSING'], records: [] } };
    expect(summary(none)).toContain('Record its usage rights');
    expect(summary({ ...none, release: { ...file.release, allowed: false } })).toContain('Not yet');
    expect(summary({ ...none, release: { ...file.release, allowed: false } })).not.toContain('usage rights');
  });

  it('offers the form only for a version that may be delivered, and never claims to send it', () => {
    expect(panel(file)).toContain('It sends nothing.');
    expect(panel(file)).toContain('Record that version 1 was handed over');
    expect(panel({ ...file, handover: { ...file.handover, ready: false } })).not.toContain('<form');
    expect(panel({ ...file, handover: { ...file.handover, records: [{ ...row, recipient: '<img src=x>' }] } })).not.toContain('<img');
  });

  it('records exactly the version on screen, and takes back exactly one record', async () => {
    const sent: { url: string; init: RequestInit }[] = [];
    vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
      sent.push({ url: String(url), init });
      return new Response(JSON.stringify({ handover: row }), { status: 201, headers: { 'Content-Type': 'application/json' } });
    });
    await recordHandover('p1', 'a1', { version: 3, recipient: 'Halden', note: '' }, 'key-1');
    await takeBackHandover('p1', 'h/1');
    expect(sent[0].url).toMatch(/\/agency-os\/projects\/p1\/deliverables\/a1\/handovers$/);
    expect(JSON.parse(String(sent[0].init.body))).toEqual({ version: 3, recipient: 'Halden', note: '' });
    expect(new Headers(sent[0].init.headers).get('Idempotency-Key')).toBe('key-1');
    expect(sent[1].url).toMatch(/\/agency-os\/projects\/p1\/handovers\/h%2F1\/take-back$/);
  });
});
