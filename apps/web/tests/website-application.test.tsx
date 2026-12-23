import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { UcpoInheritanceSchema, UcpoSiteViewSchema, type UcpoSiteView } from '@amc/shared';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { ApplicationCard, InheritanceResult } from '../components/ucpo/ApplicationCard';

// The view is recorded from the real backend by services/langgraph/tests/test_ucpo_contracts.py.
const fixture = JSON.parse(readFileSync(join(__dirname, '../../../packages/shared/tests/fixtures/ucpo.json'), 'utf-8'));
const view = UcpoSiteViewSchema.parse(fixture.application_site_view);
const check = (id: string, result: 'PASS' | 'FAIL') => ({
  check: 'app_journey', route: '/requests/', viewport: null, result, detail: `${id}: detail`, req_refs: [`req.app.journey.${id}`], evidence_ref: null,
});
const withQa = (checks: ReturnType<typeof check>[]): UcpoSiteView => ({
  ...view, browser_qa: { status: 'FAILED', checks, browser: {}, blocked_requests: [], screenshots: {}, note: '' },
});

describe('application card', () => {
  it('says plainly that there is no server, and what one would need', () => {
    const html = renderToStaticMarkup(<ApplicationCard view={view} />);
    expect(html).toContain('No server exists');
    expect(html).toContain('server-side validation');
  });
  it('never shows an untested behaviour as working', () => {
    const html = renderToStaticMarkup(<ApplicationCard view={view} />);
    expect(html.match(/Not tested/g)).toHaveLength(10);
    expect(html).not.toContain('Works');
  });
  it('shows each behaviour with its own browser result', () => {
    const html = renderToStaticMarkup(<ApplicationCard view={withQa([check('empty', 'PASS'), check('persist', 'FAIL')])} />);
    expect(html.match(/Works/g)).toHaveLength(1);
    expect(html.match(/Fails/g)).toHaveLength(1);
    expect(html.match(/Not tested/g)).toHaveLength(8);
  });
  it('renders nothing for a site without an application', () => {
    expect(renderToStaticMarkup(<ApplicationCard view={UcpoSiteViewSchema.parse(fixture.site_view)} />)).toBe('');
  });
});

describe('brand check result', () => {
  const report = UcpoInheritanceSchema.parse(fixture.inheritance);
  it('gives no verdict for a site that is not made from a brand', () => {
    expect(renderToStaticMarkup(<InheritanceResult report={report} />)).toContain('not made from an approved brand');
  });
  it('lists what drifted and what was not checked', () => {
    const html = renderToStaticMarkup(<InheritanceResult report={{ ...report, brand_id: 'b', status: 'DRIFTED', checks: [
      { surface: 'website', check: 'colours', detail: 'not in the approved palette: #ff00aa', result: 'FAIL' },
      { surface: 'media', check: 'drift_scan', detail: 'no media has been produced for this brand', result: 'NOT_RUN' }] }} />);
    expect(html).toContain('#ff00aa');
    expect(html).toContain('Not checked');
    expect(html).toContain('no longer follows');
  });
});
