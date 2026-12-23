import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ImprovementCandidateSchema, MetricReadingSchema, type ImprovementCandidate, type MetricReading } from '@amc/shared';
import { ImprovementList, ReadingList, describeReading } from '../components/mission-control/ResultsPanel';
import { reviewImprovement } from '../lib/api/projects';

const fixture = JSON.parse(readFileSync(join(__dirname, '../../../packages/shared/tests/fixtures/project-os.json'), 'utf-8'));
const measured = MetricReadingSchema.parse(fixture.MetricReading);
const missing: MetricReading = { ...measured, metric_id: 'sales.cac', label: 'Customer acquisition cost', status: 'NOT_MEASURED', value: null, reason: 'nothing has been recorded' };
const accepted = ImprovementCandidateSchema.parse(fixture.ImprovementCandidate);
const open: ImprovementCandidate = { ...accepted, status: 'PROPOSED', reviewed_by: null, review_reason: null };
const list = (items: ImprovementCandidate[]) => renderToStaticMarkup(<ImprovementList items={items} onReview={async () => undefined} />);

afterEach(() => vi.unstubAllGlobals());

describe('results and improvements', () => {
  it('never shows a missing result as a number', () => {
    expect(describeReading(missing)).toBe('Not measured: nothing has been recorded');
    expect(describeReading({ ...missing, value: 0 })).toContain('Not measured');
    expect(describeReading(measured)).toBe('4%');
  });

  it('labels synthetic numbers as test data', () => {
    expect(describeReading({ ...measured, status: 'SYNTHETIC' })).toBe('4% (test data, not a real result)');
    expect(describeReading({ ...measured, status: 'MIXED' })).toContain('partly test data');
  });

  it('keeps marketing outcomes and the system’s own work apart, with source and limits', () => {
    const html = renderToStaticMarkup(<ReadingList readings={[measured, missing, { ...measured, metric_id: 'scheduler.failure_rate', kind: 'OPERATIONAL', label: 'Scheduled jobs that failed' }]} />);
    expect(html.indexOf('Marketing results')).toBeLessThan(html.indexOf('Our own work'));
    expect(html).toContain('ga4:export-11');
    expect(html).toContain('Last click only.');
    expect(html).toContain('2026-09-01 to 2026-09-30');
  });

  it('shows what a proposal rests on, its limits and what accepting does not do', () => {
    const html = list([open]);
    expect(html).toContain('No cause is shown.');
    expect(html).toContain('Draft a campaign revision.');
    expect(html).toContain('evidence:msr-1');
    expect(html).toContain('aria-label="Review: Conversion rate fell."');
  });

  it('offers no second review once decided', () => {
    const html = list([accepted]);
    expect(html).toContain('Accepted by u2');
    expect(html).not.toContain('aria-label="Review:');
  });

  it('sends the version of the evidence that was shown', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ candidate: accepted }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
    vi.stubGlobal('fetch', fetchMock);
    await reviewImprovement('p1', open, 'ACCEPT', 'Checked');
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toContain('/projects/p1/improvements/worsened-1/review');
    expect(JSON.parse(String(init.body))).toEqual({ decision: 'ACCEPT', reason: 'Checked', expected_hash: open.content_hash });
  });
});
