import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MemoryRecordSchema, MetricReadingSchema, WithdrawnFigureSchema, type MemoryRecord, type WithdrawnFigure } from '@amc/shared';
import { SavedFigures } from '../components/mission-control/SavedFigures';
import { isNewsTo, savedNote } from '../components/mission-control/ResultsPanel';
import { SaveFigureButton } from '../components/mission-control/SaveFigureButton';
import { listMemory, listWithdrawnFigures, saveFigure, withdrawFigure } from '../lib/api/agencyOs';
import { draftToSave, savedFigures, withWarning, type FigureDraft } from '../lib/results/savedFigures';

const fixture = JSON.parse(readFileSync(join(__dirname, '../../../packages/shared/tests/fixtures/project-os.json'), 'utf-8'));
const rate = MetricReadingSchema.parse(fixture.MetricReading);
const NOW = new Date('2026-10-10T12:00:00Z');
const record = (over: Partial<MemoryRecord> = {}): MemoryRecord => ({
  ...MemoryRecordSchema.parse(fixture.MemoryRecord), scope: 'M5_PERFORMANCE', authority: 'VERIFIED_EVIDENCE', subject_key: 'conversion',
  body: { 'acquisition.conversion_rate': 0.04, conversions: 20, window: '2026-09-01/2026-09-30', scope: 'website' }, ...over,
});
const show = (...records: MemoryRecord[]) => renderToStaticMarkup(<SavedFigures figures={savedFigures(records, [rate], NOW)} onSave={async () => undefined} onWithdraw={async () => undefined} />);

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

describe('saving and replacing a figure', () => {
  const RATE = 'acquisition.conversion_rate';
  const only = { [RATE]: 0.03, window: rate.window, scope: rate.scope };
  const draft = (records: MemoryRecord[] = [], reading = rate) => draftToSave(reading, records, [reading], NOW);
  const replacement = (over: Partial<MemoryRecord>, readings = [rate]) => savedFigures([record({ outdated: true, body: only, ...over })], readings, NOW)[0].replacement;

  it('saves exactly what the reading shows, with its period, scope and measurements', () => {
    expect(draft()).toMatchObject({
      body: { [RATE]: rate.value, window: rate.window, scope: rate.scope }, sourceRefs: rate.evidence_refs, goodUntil: null,
      subjectKey: `performance.${RATE}.${rate.window}.${rate.scope}`,
    });
  });

  it('keeps every period and scope apart, within the length the server accepts', () => {
    const keys = [rate, { ...rate, scope: 'x'.repeat(120) }, { ...rate, window: '2026-08-01/2026-08-31' }].map((r) => draft([], r)?.subjectKey ?? '');
    expect(new Set(keys).size).toBe(3);
    expect(Math.max(...keys.map((key) => key.length))).toBeLessThanOrEqual(200);
  });

  it('never offers test data, a missing number or our own work', () => {
    for (const over of [{ status: 'SYNTHETIC' }, { status: 'MIXED' }, { status: 'NOT_MEASURED', value: null }, { kind: 'OPERATIONAL' }] as const) {
      expect(draft([], { ...rate, ...over })).toBeNull();
    }
  });

  it('is not offered twice: a verified figure needs nothing and an outdated one is replaced where it is shown', () => {
    expect(draft([record({ body: { ...only, [RATE]: rate.value } })])).toBeNull();
    expect(draft([record({ body: only, outdated: true })])).toBeNull();
    expect(draft([record({ body: { ...only, scope: 'newsletter' } })])).not.toBeNull();
    expect(draft([record({ body: only, status: 'SUPERSEDED' })])).not.toBeNull();
  });

  it('replaces the same record with the current number and keeps an end date still to come', () => {
    const later = '2026-12-01T00:00:00+00:00';
    expect(replacement({ fresh_until: later })).toMatchObject({ subjectKey: 'conversion', body: { ...only, [RATE]: 0.04 }, goodUntil: later, dropsEndDate: false });
    const html = show(record({ outdated: true, body: only }));
    expect(html).toContain('Measured now: Conversion rate: 4%.');
    expect(html).toContain('aria-label="Replace with this figure: Conversion rate: 4%, 2026-09-01 to 2026-09-30, website"');
  });

  it('says so when replacing removes an end date that has passed', () => {
    const passed = { outdated: false, fresh_until: '2026-10-01T00:00:00+00:00' };
    expect(replacement(passed)).toMatchObject({ goodUntil: null, dropsEndDate: true });
    expect(show(record({ ...passed, body: only }))).toContain('The new figure will have no end date.');
  });

  it('offers no replacement that would drop a figure or move it to another period or scope', () => {
    expect(replacement({ body: { ...only, conversions: 20 } })).toBeNull();
    expect(replacement({ body: { ...only, note: 'up' } })).toBeNull();
    expect(replacement({ body: { [RATE]: 0.03 } })).toBeNull();
    expect(replacement({}, [{ ...rate, scope: 'newsletter' }])).toBeNull();
    expect(replacement({}, [{ ...rate, status: 'NOT_MEASURED', value: null }])).toBeNull();
    expect(show(record({ outdated: true, body: { [RATE]: 0.03 } }))).toContain('It cannot be replaced here');
  });

  it('asks for verified performance memory and reports only a stored figure as saved', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ status: 'ACTIVE', memory: {}, reason: null }), { status: 201, headers: { 'Content-Type': 'application/json' } }));
    vi.stubGlobal('fetch', fetchMock);
    const figure = draft();
    if (!figure) throw new Error('expected a figure to save');
    await expect(saveFigure('p1', figure)).resolves.toBe('ACTIVE');
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toMatch(/\/projects\/p1\/memory$/);
    expect(JSON.parse(String(init.body))).toMatchObject({ scope: 'M5_PERFORMANCE', authority: 'VERIFIED_EVIDENCE', body: figure.body, source_refs: figure.sourceRefs });
    expect(savedNote('ACTIVE', false)).toBe('Saved as a verified figure.');
    expect(savedNote('DUPLICATE', false)).toBe('That figure is already saved.');
    expect(() => savedNote('QUARANTINED', true)).toThrow('Not in use');
  });
});

describe('withdrawing a saved figure', () => {
  it('is offered for every figure, named, and asks for a reason before anything happens', () => {
    const html = show(record(), record({ memory_id: 'old', outdated: true, body: { conversions: 7 } }));
    expect(html.match(/>Withdraw…</g)).toHaveLength(2);
    expect(html).toContain('aria-label="Withdraw: Conversion rate: 4%, conversions: 20, 2026-09-01 to 2026-09-30, website"');
    expect(html).not.toContain('Withdraw this figure');
  });

  it('sends the reason for that exact record and reads back that it is out of use', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ memory: record({ status: 'INVALIDATED' }) }),
      { status: 200, headers: { 'Content-Type': 'application/json' } }));
    vi.stubGlobal('fetch', fetchMock);
    await expect(withdrawFigure('p1', 'mem/1', 'Counted test orders')).resolves.toMatchObject({ status: 'INVALIDATED' });
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toMatch(/\/projects\/p1\/memory\/mem%2F1\/withdraw$/);
    expect(JSON.parse(String(init.body))).toEqual({ reason: 'Counted test orders' });
  });
});

describe('saving a number that was withdrawn before', () => {
  const RATE = 'acquisition.conversion_rate';
  const withdrawal = (over: Partial<WithdrawnFigure> = {}): WithdrawnFigure => ({
    ...WithdrawnFigureSchema.parse(fixture.WithdrawnFigure), body: { [RATE]: rate.value, window: rate.window, scope: rate.scope }, ...over,
  });
  const draft = (...withdrawals: WithdrawnFigure[]): FigureDraft => {
    const figure = withWarning(draftToSave(rate, [], [rate], NOW), withdrawals);
    if (!figure) throw new Error('expected a figure to save');
    return figure;
  };
  const button = (figure: FigureDraft, replaces = false) => renderToStaticMarkup(<SaveFigureButton figure={figure} replaces={replaces} onSave={async () => undefined} />);

  it('says who withdrew it, when and why, and does not save on the first press', () => {
    const html = button(draft(withdrawal()));
    expect(html).toContain('u2 withdrew this number on 2026-10-02: The export counted test orders');
    expect(html).toContain('>Save as verified figure…<');
    expect(html).not.toContain('anyway');
    expect(button(draft(withdrawal()), true)).toContain('>Replace with this figure…<');
    expect(button(draft())).toContain('>Save as verified figure<');
  });

  it('warns about the same number for the same period and scope only', () => {
    for (const body of [{ [RATE]: 0.03 }, { window: '2026-08-01/2026-08-31' }, { scope: 'newsletter' }]) {
      expect(draft(withdrawal({ body: { ...withdrawal().body, ...body } })).withdrawn).toBeNull();
    }
    expect(draft(withdrawal({ body: { ...withdrawal().body, conversions: 20 } })).withdrawn).not.toBeNull();
    expect(draft(withdrawal({ body: { [RATE]: rate.value ?? 0 } })).withdrawn).not.toBeNull();
  });

  it('shows the newest withdrawal and notices one made while the page was open', () => {
    const [newer, older] = [withdrawal({ memory_id: 'b', reason: 'Still wrong' }), withdrawal({ memory_id: 'a' })];
    expect(draft(newer, older).withdrawn?.reason).toBe('Still wrong');
    expect(isNewsTo(draft(older), [newer, older])).toBe(true);
    expect(isNewsTo(draft(), [older])).toBe(true);
    expect(isNewsTo(draft(older), [older])).toBe(false);
    expect(isNewsTo(draft(), [withdrawal({ body: { [RATE]: 0.03 } })])).toBe(false);
  });

  it('reads the withdrawals of that project', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ withdrawals: [withdrawal()] }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
    vi.stubGlobal('fetch', fetchMock);
    await expect(listWithdrawnFigures('p1')).resolves.toEqual([withdrawal()]);
    expect(String((fetchMock.mock.calls[0] as unknown as [string])[0])).toMatch(/\/projects\/p1\/memory\/withdrawals$/);
  });
});
