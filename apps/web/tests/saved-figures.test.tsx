import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MemoryRecordSchema, MetricReadingSchema, type MemoryRecord } from '@amc/shared';
import { SavedFigures } from '../components/mission-control/SavedFigures';
import { listMemory } from '../lib/api/agencyOs';
import { savedFigures } from '../lib/results/savedFigures';

const fixture = JSON.parse(readFileSync(join(__dirname, '../../../packages/shared/tests/fixtures/project-os.json'), 'utf-8'));
const rate = MetricReadingSchema.parse(fixture.MetricReading);
const NOW = new Date('2026-10-10T12:00:00Z');
const record = (over: Partial<MemoryRecord> = {}): MemoryRecord => ({
  ...MemoryRecordSchema.parse(fixture.MemoryRecord), scope: 'M5_PERFORMANCE', authority: 'VERIFIED_EVIDENCE', subject_key: 'conversion',
  body: { 'acquisition.conversion_rate': 0.04, conversions: 20, window: '2026-09-01/2026-09-30', scope: 'website' }, ...over,
});
const show = (...records: MemoryRecord[]) => renderToStaticMarkup(<SavedFigures figures={savedFigures(records, [rate], NOW)} />);

afterEach(() => vi.unstubAllGlobals());

describe('saved figures', () => {
  it('shows a verified figure as the measurements list names it, with its period, scope and who saved it', () => {
    const html = show(record());
    expect(html).toContain('Conversion rate: 4%');
    expect(html).toContain('conversions: 20<');
    expect(html).toContain('2026-09-01 to 2026-09-30, website. Saved by u1 on 2026-10-01.');
    expect(html).toContain('>Verified<');
    expect(html).not.toContain('attention');
  });

  it('warns in words about a figure its measurements no longer show, and never calls it verified', () => {
    const html = show(record({ outdated: true }));
    expect(html).toContain('>Outdated<');
    expect(html).toContain('Do not use this figure.');
    expect(html).toContain('1 saved figure needs attention.');
    expect(html).not.toContain('>Verified<');
  });

  it('warns once the date a figure was good until has passed', () => {
    expect(show(record({ fresh_until: '2026-10-10T11:59:59+00:00' }))).toContain('>Expired<');
    expect(show(record({ fresh_until: '2026-10-10T13:00:00+00:00' }))).toContain('>Verified<');
  });

  it('puts figures that need attention first, then the newest', () => {
    const order = savedFigures([
      record({ memory_id: 'old', created_at: '2026-10-01T00:00:00+00:00' }), record({ memory_id: 'new', created_at: '2026-10-05T00:00:00+00:00' }),
      record({ memory_id: 'outdated', created_at: '2026-09-01T00:00:00+00:00', outdated: true }),
    ], [rate], NOW).map((figure) => figure.id);
    expect(order).toEqual(['outdated', 'new', 'old']);
  });

  it('leaves out notes, replaced figures and other kinds of memory', () => {
    const html = show(record({ authority: 'WORKING_CONTEXT' }), record({ status: 'SUPERSEDED' }), record({ status: 'INVALIDATED' }), record({ scope: 'M4_EVIDENCE' }));
    expect(html).toContain('No verified figures have been saved');
  });

  it('does not repeat a claim that was typed into an older record', () => {
    const html = show(record({ outdated: true, body: { promoted_by: 'Conversion rate was 20%', note: 'up 20%' } }));
    expect(html).not.toContain('20%');
    expect(html).toContain('This record holds no measured figure');
    expect(html).toContain('Period and scope were not saved with it');
  });

  it('names the experiment a result belongs to, and does not round a small result to nothing', () => {
    const html = show(record({ body: { experiment_lift: 0.004, experiment_id: 'exp-a' } }));
    expect(html).toContain('experiment lift: 0.004');
    expect(html).toContain('experiment exp-a');
  });

  it('asks only for performance memory', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ memory: [record()] }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
    vi.stubGlobal('fetch', fetchMock);
    await expect(listMemory('p1', 'M5_PERFORMANCE')).resolves.toHaveLength(1);
    expect(String((fetchMock.mock.calls[0] as unknown as [string])[0])).toMatch(/\/projects\/p1\/memory\?scope=M5_PERFORMANCE$/);
  });
});
