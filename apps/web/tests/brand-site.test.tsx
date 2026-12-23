import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { UcpoSiteViewSchema } from '@amc/shared';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { BrandChoice, checkMapping, ownBrands } from '../components/ucpo/BrandSiteIntake';
import { siteRevision } from '../components/ucpo/ApplicationCard';
import { compileFromBrand } from '../lib/api/ucpo';

const read = (name: string) => JSON.parse(readFileSync(join(__dirname, '../../../packages/shared/tests/fixtures', name), 'utf-8'));
const recorded = read('brand-web.json');
const brand = (id: string, owner: string) => ({
  brand_id: id, tenant_id: 't', owner_project_id: owner, display_name: `Brand ${id}`, created_by: 'a', created_at: '2026-01-01T00:00:00Z',
});

afterEach(() => vi.unstubAllGlobals());

describe('site from an approved brand', () => {
  it('offers only brands the project owns, because the server refuses any other', () => {
    expect(ownBrands([brand('a', 'p1'), brand('b', 'p2')], 'p1').map((b) => b.brand_id)).toEqual(['a']);
  });
  it('explains an empty choice instead of showing a dead control', () => {
    expect(renderToStaticMarkup(<BrandChoice brands={[]} value="" onChange={() => undefined} />)).toContain('This project owns no brand');
  });
  it('takes a mapping of references and names what is wrong with anything else', () => {
    expect(checkMapping(JSON.stringify(recorded.request.mapping)).problem).toBeNull();
    expect(checkMapping('').problem).toContain('Paste');
    expect(checkMapping('{').problem).toContain('not valid JSON');
    expect(checkMapping(JSON.stringify({ ...recorded.request.mapping, organization: 'Unapproved words' })).problem).toContain('organization');
    expect(checkMapping(JSON.stringify({ ...recorded.request.mapping, pages: [] })).problem).toContain('pages');
  });
  it('ships a sample mapping that the server contract accepts', () => {
    expect(checkMapping(readFileSync(join(__dirname, '../../../sample_ucpo_brand_mapping.json'), 'utf-8')).problem).toBeNull();
  });
  it('posts to the brand route with an idempotency key', async () => {
    const sent: { url: string; init: RequestInit }[] = [];
    vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
      sent.push({ url: String(url), init });
      return new Response(JSON.stringify(recorded.response), { status: 201, headers: { 'Content-Type': 'application/json' } });
    });
    await compileFromBrand('p1', recorded.request);
    expect(sent[0].url).toMatch(/\/ucpo\/projects\/p1\/sites\/from-brand$/);
    expect(new Headers(sent[0].init.headers).get('Idempotency-Key')).toBeTruthy();
    expect(JSON.parse(String(sent[0].init.body)).brand_id).toBe(recorded.request.brand_id);
  });
});

describe('brand check freshness', () => {
  const view = UcpoSiteViewSchema.parse(read('ucpo.json').application_site_view);
  it('belongs to one project and one revision, so an old report never describes a new site', () => {
    const [stage, value] = Object.entries(view.stages)[0];
    const remade = { ...view, stages: { ...view.stages, [stage]: { ...value, version: value.version + 1 } } };
    expect(siteRevision(view)).toBe(siteRevision({ ...view }));
    expect(siteRevision(remade)).not.toBe(siteRevision(view));
    expect(siteRevision({ ...view, project_id: 'another' })).not.toBe(siteRevision(view));
  });
});
