import type { MemoryRecord } from '@amc/shared';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { WaitingBrand } from '../components/agency/views/BrandCanon';
import { brandCanon } from '../lib/agency/brandCanon';
import { confirmBrand, proposeBrand } from '../lib/api/agencyOs';

const palette = { primary: '#5b1a22', secondary: '#665d52', surface: '#ece6da', text: '#121212' };
const record = (id: string, name: string, over: Partial<MemoryRecord> = {}): MemoryRecord => ({
  memory_id: id, outdated: false, tenant_id: 't', project_id: 'p1', thread_id: null, scope: 'M2_PROJECT', authority: 'WORKING_CONTEXT', subject_key: 'brand.identity',
  body: { brand_name: name, palette }, source_refs: ['art:brand_core:v1'], fresh_until: null, status: 'QUARANTINED', supersedes: null,
  content_hash: 'a'.repeat(64), created_by: 'designer', created_at: '2026-12-29T10:00:00+00:00', ...over,
});
const canon = record('m-canon', 'Halden', { scope: 'M1_BRAND_CANON', authority: 'BRAND_CANON', status: 'ACTIVE', created_by: 'director' });

afterEach(() => vi.unstubAllGlobals());

describe('the brand canon on Projects', () => {
  it('shows the confirmed brand and only the newest open proposal', () => {
    const state = brandCanon([
      record('m-new', 'Halden and Fen', { created_at: '2026-12-29T12:00:00+00:00' }), canon, record('m-old', 'Halden & Fen'),
      record('m-done', 'Replaced', { status: 'SUPERSEDED', created_at: '2026-12-29T13:00:00+00:00' }),
      record('m-talk', 'Said in chat', { scope: 'M3_CONVERSATION', created_at: '2026-12-29T14:00:00+00:00' }),
      record('m-odd', 'No colours', { body: { brand_name: 'No colours' }, created_at: '2026-12-29T15:00:00+00:00' }),
    ]);
    expect(state.confirmed?.name).toBe('Halden');
    expect(state.waiting?.memoryId).toBe('m-new');
    expect(brandCanon([canon]).waiting).toBeNull();
  });

  it('shows who proposed what, and offers Confirm only to an approver', () => {
    const waiting = brandCanon([record('m1', 'Halden')]).waiting!;
    const render = (userId: string, canApprove: boolean) =>
      renderToStaticMarkup(<WaitingBrand brand={waiting} userId={userId} canApprove={canApprove} busy={false} onConfirm={() => undefined} />);
    expect(render('director', true)).toContain('Proposed by designer');
    expect(render('director', true)).toContain('#5b1a22');
    expect(render('director', true)).toContain('<button');
    expect(render('editor', false)).not.toContain('<button');
    expect(render('designer', true)).toContain('another approver must confirm it');
  });

  it('proposes without approving, and confirms the exact record on screen', async () => {
    const sent: { url: string; body: unknown }[] = [];
    vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
      sent.push({ url: String(url), body: JSON.parse(String(init.body)) });
      return new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } });
    });
    await proposeBrand('p1', 'brand.identity', 'Halden', palette);
    await confirmBrand('p1', 'm/1');
    expect(sent[0]?.body).toMatchObject({ scope: 'M2_PROJECT', authority: 'WORKING_CONTEXT' });
    expect(sent[1]?.url).toMatch(/\/projects\/p1\/memory\/m%2F1\/promote$/);
    expect(sent[1]?.body).toEqual({ to_authority: 'BRAND_CANON' });
  });
});
