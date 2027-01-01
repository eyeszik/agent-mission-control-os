import type { AvicNote, AvicNoteReview } from '@amc/shared';
import { describe, expect, it } from 'vitest';
import { boxStyle, cropStyle, parseRegion, parseSize, regionFromCorners, reviewOf, toText, verdictText, viewText } from '../lib/avic/notes';

const region = { x: 1250, y: 5000, width: 2500, height: 1000 };
const proof = { asset_id: 'frequency', svg_version: 2, svg_sha256: 'a'.repeat(64), preview_version: 2, preview_sha256: 'b'.repeat(64) };
const review = (over: Partial<AvicNoteReview>): AvicNoteReview => ({
  review_id: 'c'.repeat(64), approval_id: 'a1', status: 'MET', anchor: 'RESOLVED', candidate: proof, current: true, decided_at: 'now',
  target: { element_id: 'letter-4-q', letterform: null, region }, decided_by: { kind: 'AI', id: 'agent:x' }, judgement: null,
  viewing: { display_width_css_px: 600, print_width_mm: null, viewing_distance_mm: null }, view: { basis: 'SCREEN_SIZE', width_px: 600 }, ...over,
});

describe('visual note regions', () => {
  it('round-trips typed percentages', () => expect(parseRegion(toText(region))).toEqual({ region, reason: null }));
  it('explains each refused value', () => {
    expect(parseRegion({ ...toText(region), x: '' }).reason).toMatch(/number/);
    expect(parseRegion({ ...toText(region), width: '0.5' }).reason).toMatch(/at least 1%/);
    expect(parseRegion({ ...toText(region), x: '90' }).reason).toMatch(/past the edge/);
  });
  it('stays inside the artwork however the pointer moves', () => {
    expect(regionFromCorners([0.5, 0.5], [0.2, 0.1])).toEqual({ x: 2000, y: 1000, width: 3000, height: 4000 });
    for (const r of [regionFromCorners([0.9, 0.9], [2, 2]), regionFromCorners([1, 1], [1, 1]), regionFromCorners([-1, -1], [-1, -1])]) {
      expect(parseRegion(toText(r)).reason).toBeNull();
    }
  });
  it('marks and crops the same part of the artwork at any size', () => {
    expect(boxStyle(region)).toEqual({ left: '12.5%', top: '50%', width: '25%', height: '10%' });
    const { frame, image } = cropStyle(region, 400, 1.5);
    expect(frame).toEqual({ width: 100, height: 60 });
    expect([image.marginLeft, image.marginTop]).toEqual([-50, -300]);
  });
});

describe('size in a placement', () => {
  it('takes a complete size in the units of the placement, or none', () => {
    expect(parseSize({ width: '600', distance: '2000' }, 'print')).toEqual({ size: { print_width_mm: 600, viewing_distance_mm: 2000 }, reason: null });
    expect(parseSize({ width: '600', distance: '' }, 'screen')).toEqual({ size: { display_width_css_px: 600 }, reason: null });
    expect(parseSize({ width: '', distance: ' ' }, 'print')).toEqual({ size: null, reason: null });
    expect(parseSize({ width: '600', distance: '' }, 'print').reason).toMatch(/both/);
    expect(parseSize({ width: '-1', distance: '' }, 'screen').reason).toMatch(/whole number/);
  });
  it('says what the picture stands for', () => {
    expect(viewText({ basis: 'PREVIEW_ONLY', width_px: 448 })).toMatch(/no verdict/);
    expect(verdictText(review({ view: { basis: 'SIMULATED_PRINT_SIZE', width_px: 806 } }))).toContain('met at simulated print size, decided by AI reviewer');
  });
});

describe('verdict wording', () => {
  it('names the version, who decided, and whether it is still the latest', () => {
    expect(verdictText(review({}))).toBe('frequency, version 2: met, decided by AI reviewer');
    expect(verdictText(review({ current: false }))).toContain('Superseded');
    expect(verdictText(review({ status: 'NOT_MET', decided_by: { kind: 'PERSON', id: 'bob' } }))).toContain('not met, decided by bob');
  });
  it('never shows a verdict on another version', () => {
    const note = { reviews: [review({})] } as unknown as AvicNote;
    expect(reviewOf(note, proof)).not.toBeNull();
    expect(reviewOf(note, { ...proof, svg_version: 3 })).toBeNull();
  });
});
