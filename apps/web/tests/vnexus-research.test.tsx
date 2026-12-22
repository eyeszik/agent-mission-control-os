import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ResearchInvalidation, ResearchRegeneration } from '@amc/shared';
import { DesignSystemView } from '../components/mission-control/vnexus/BrandBookArea';
import { ResearchHealthLine, StaleResearchList } from '../components/mission-control/vnexus/ResearchAreas';
import { invalidateStaleResearch, researchRegeneration, sweepResearch } from '../lib/api/vnexus';
import { bookTokens } from '../lib/api/vnexusBrandbook';
import { describeFailures, settle, valueOf } from '../lib/design/settle';
import { healthSummary, invalidationSummary, researchHealth, staleReason, sweepSummary } from '../lib/design/vnexus-research';

const REF = 'strategy.decision:positioning';
const plan = (o: Partial<ResearchRegeneration> = {}): ResearchRegeneration => ({
  brand_id: 'b1', status: 'CURRENT', checked: 2, stale_evidence: [], impact: { changed: [], affected: [] }, ...o,
});
const stale = plan({
  status: 'REGENERATION_REQUIRED',
  stale_evidence: [{ evidence_node_id: 'e1', ref: REF, project_id: 'p1', status: 'REVISED', genome_version_node_id: 'g1', genome_version_id: 'v1', keys: ['strategy.promise'] }],
  impact: { changed: ['g1'], affected: [{ node_id: 'a1', kind: 'Asset', label: 'Launch poster', path: ['g1', 'a1'] }] },
});
const outcome = (o: Partial<ResearchInvalidation> = {}): ResearchInvalidation => ({
  brand_id: 'b1', status: 'REGENERATION_REQUIRED', stale_refs: [REF], invalidated: ['a1'], review_required: [], remediation_requests: ['r1'], ...o,
});
const respond = (body: unknown, status = 200) => vi.fn().mockImplementation(async () =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }));

afterEach(() => vi.unstubAllGlobals());

describe('research health', () => {
  it('never reports an uncited genome as verified', () => {
    expect(researchHealth(plan({ checked: 0 }))).toBe('NOTHING_CITED');
    expect(healthSummary(plan({ checked: 0 }))).toContain('nothing to check');
    expect(renderToStaticMarkup(<ResearchHealthLine plan={plan({ checked: 0 })} />)).not.toContain('current<');
  });
  it('counts one source cited by two genome versions once', () => {
    const two = { ...stale, stale_evidence: [stale.stale_evidence[0], { ...stale.stale_evidence[0], genome_version_node_id: 'g2' }] };
    expect(healthSummary(two)).toBe('1 of 2 cited sources no longer current.');
  });
  it('explains known reasons and still names an unknown one', () => {
    expect(staleReason('REVISED')).toContain('revised after');
    expect(staleReason('RIGHTS_EXPIRED')).toBe('The source is rights expired.');
  });
  it('shows the source, the values to revise and what was built on it', () => {
    const html = renderToStaticMarkup(<StaleResearchList plan={stale} />);
    for (const text of [REF, 'strategy.promise', 'Asset: Launch poster']) expect(html).toContain(text);
  });
});

describe('outcome summaries', () => {
  it('distinguishes changed, unchanged and current', () => {
    expect(invalidationSummary(outcome())).toBe('1 output invalidated, 0 need review, 1 edit request on record.');
    expect(invalidationSummary(outcome({ invalidated: [], remediation_requests: [] }))).toBe('No stored output needed invalidating.');
    expect(invalidationSummary(outcome({ status: 'CURRENT' }))).toContain('nothing was changed');
  });
  it('does not hide skipped brands in a partial sweep', () => {
    const skipped = [{ brand_id: 'b2', reason: 'FORBIDDEN' as const }];
    expect(sweepSummary({ status: 'PARTIAL', checked_brands: 3, results: [], skipped })).toContain('1 skipped');
    expect(sweepSummary({ status: 'PARTIAL', checked_brands: 3, results: [outcome()], skipped })).toContain('1 skipped');
  });
});

describe('API client', () => {
  it('calls the three A13 routes and unwraps their envelopes', async () => {
    const get = respond({ plan: stale }); vi.stubGlobal('fetch', get);
    expect((await researchRegeneration('b/1')).status).toBe('REGENERATION_REQUIRED');
    expect(String(get.mock.calls[0][0])).toContain('/vnexus/brands/b%2F1/research/regeneration');
    const post = respond({ result: outcome() }); vi.stubGlobal('fetch', post);
    expect((await invalidateStaleResearch('b1')).invalidated).toEqual(['a1']);
    expect(post.mock.calls[0][1].method).toBe('POST');
    vi.stubGlobal('fetch', respond({ result: { status: 'CURRENT', checked_brands: 1, results: [], skipped: [] } }));
    expect((await sweepResearch()).checked_brands).toBe(1);
  });
  it('surfaces a refused sweep instead of reporting success', async () => {
    vi.stubGlobal('fetch', respond({ detail: 'requires tenant-wide project access' }, 403));
    await expect(sweepResearch()).rejects.toThrow(/tenant-wide/);
  });
  it('requests tokens for the exact scope and project', async () => {
    const get = respond({}); vi.stubGlobal('fetch', get);
    await bookTokens('b1', { scope: 'brand', scope_ref: 'b1', project_id: 'p1' }, 'css');
    expect(String(get.mock.calls[0][0])).toContain('/brandbook/design-tokens.css?scope=brand&scope_ref=b1&project_id=p1');
  });
});

describe('brand book design system', () => {
  const ref = { artifact_id: 'a', version: 1, sha256: 'a'.repeat(64) };
  const show = (design: Parameters<typeof DesignSystemView>[0]['design']) =>
    renderToStaticMarkup(<DesignSystemView design={design} busy={false} onDownload={() => undefined} />);
  it('offers downloads only when tokens were produced', () => {
    expect(show({ status: 'PRODUCED', reason: null, tokens: ref, css: ref, source_hash: 'a'.repeat(64) })).toContain('DTCG JSON');
    const missing = show({ status: 'NOT_PRODUCED', reason: 'PALETTE_INCOMPLETE', tokens: null, css: null, source_hash: null });
    expect(missing).toContain('all five colours'); expect(missing).not.toContain('Download');
    expect(show(undefined)).toContain('no design tokens');
  });
});

describe('independent sections', () => {
  it('keeps what loaded and names what was refused, once per cause', async () => {
    const genome = await settle(Promise.resolve('genome'));
    const scan = await settle(Promise.reject(new Error('needs tenant-wide access')));
    expect([valueOf(genome), valueOf(scan)]).toEqual(['genome', null]);
    expect(describeFailures({ genome, scan, twin: scan })).toEqual(['Not shown (scan, twin): needs tenant-wide access']);
  });
});

describe('state ownership', () => {
  const source = (name: string) => readFileSync(resolve(__dirname, `../components/mission-control/vnexus/${name}`), 'utf8');
  it('remounts brand- and scope-bound state on a switch', () => {
    expect(source('VnexusStudio.tsx')).toContain('<Fragment key={brandId}>');
    expect(source('BrandBookArea.tsx')).toContain('<BookPanel key={');
  });
});
