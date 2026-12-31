import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MemoryRecordSchema, MetricReadingSchema, type MemoryRecord } from '@amc/shared';
import { ReadingList } from '../components/mission-control/ResultsPanel';
import { SavedFigures, SaveFigure } from '../components/mission-control/SavedFigures';
import { listMemory, saveVerifiedFigure } from '../lib/api/agencyOs';
import { saveChoice, savedFigures, type SaveChoice } from '../lib/results/savedFigures';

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

const WHERE = { window: '2026-09-01/2026-09-30', scope: 'website' };
const only = (over: Partial<MemoryRecord> = {}) => record({ body: { 'acquisition.conversion_rate': 0.04, ...WHERE }, ...over });
const subject = (choice: SaveChoice) => (choice.state === 'SAVEABLE' ? choice.figure.subjectKey : choice.state);

describe('saving a confirmed result', () => {
  it('saves the number shown, with its own period, scope and evidence', () => {
    expect(saveChoice(rate, [], NOW)).toEqual({ state: 'SAVEABLE', figure: {
      subjectKey: 'performance.acquisition.conversion_rate.2026-09-01/2026-09-30.website',
      body: { 'acquisition.conversion_rate': 0.04, ...WHERE }, sourceRefs: rate.evidence_refs,
    } });
  });

  it('is offered for nothing but a confirmed marketing result', () => {
    const cannot = [{ status: 'SYNTHETIC' }, { status: 'MIXED' }, { status: 'NOT_MEASURED', value: null }, { kind: 'OPERATIONAL' }, { window: null }] as const;
    for (const over of cannot) expect(saveChoice({ ...rate, ...over }, [], NOW).state).toBe('NOT_CONFIRMED');
  });

  it('is not offered again while the figure is saved, but is for another period or scope', () => {
    expect(saveChoice(rate, [only()], NOW).state).toBe('VERIFIED');
    expect(saveChoice(rate, [only({ fresh_until: '2026-10-01T00:00:00+00:00' })], NOW).state).toBe('EXPIRED');
    expect(saveChoice({ ...rate, scope: 'newsletter' }, [only()], NOW).state).toBe('SAVEABLE');
    expect(saveChoice(rate, [only({ authority: 'WORKING_CONTEXT' }), only({ status: 'SUPERSEDED' })], NOW).state).toBe('SAVEABLE');
  });

  it('replaces an outdated figure, but not one that holds other figures too', () => {
    expect(subject(saveChoice(rate, [only({ outdated: true, subject_key: 'mine' })], NOW))).toBe('mine');
    expect(subject(saveChoice(rate, [record({ outdated: true, subject_key: 'mine' })], NOW))).toMatch(/^performance\./);
  });

  it('names the result on the button and says when it is saved', () => {
    const list = (records: MemoryRecord[]) => renderToStaticMarkup(<ReadingList readings={[rate]}
      action={(reading) => <SaveFigure reading={reading} choice={saveChoice(reading, records, NOW)} onSave={async () => undefined} />} />);
    expect(list([])).toContain('aria-label="Save as verified: Conversion rate, 2026-09-01 to 2026-09-30, website"');
    expect(list([only()])).toContain('Saved as verified');
    expect(list([only()])).not.toContain('<button');
  });

  it('never reports a figure the server set aside as saved', async () => {
    const answer = (status: string) => vi.stubGlobal('fetch', vi.fn(async () => new Response(
      JSON.stringify({ memory: only(), status, reason: 'held by other memory' }), { status: 201, headers: { 'Content-Type': 'application/json' } })));
    const figure = { subjectKey: 's', body: { ...WHERE }, sourceRefs: ['evidence:msr-1'] };
    answer('QUARANTINED');
    await expect(saveVerifiedFigure('p1', figure)).rejects.toThrow('Not saved as verified: held by other memory');
    answer('DUPLICATE');
    await expect(saveVerifiedFigure('p1', figure)).resolves.toBeUndefined();
  });
});
