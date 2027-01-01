import type { AvicParameter } from '@amc/shared';
import { describe, expect, it } from 'vitest';
import { changeBlockedReason, nameBlockedReason, parameterHint, rebuildMessage, regionLabel } from '../lib/avic/construction';

const cycles: AvicParameter = {
  name: 'cycles', unit: 'cycles per canvas width', meaning: 'How many waves cross the poster', default: 6, minimum: null, maximum: null,
  step: null, choices: [6, 9, 12], value: 6, locked: false, fixed_by_brief: false,
};
const weight: AvicParameter = { ...cycles, name: 'band_ratio', unit: 'share of the line spacing', choices: null, minimum: 0.5, maximum: 0.9, step: 0.01, value: 0.76 };

describe('why a parameter change cannot be sent', () => {
  it('allows a permitted new value', () => {
    expect(changeBlockedReason(cycles, '9', false)).toBeNull();
    expect(changeBlockedReason(weight, '0.8', false)).toBeNull();
  });
  it.each([
    [cycles, '6', false, /current value/], [cycles, '7', false, /one of 6, 9, 12/], [cycles, '9', true, /locked/],
    [weight, '', false, /Enter a number/], [weight, 'x', false, /Enter a number/], [weight, '0.95', false, /from 0.5 to 0.9/],
    [{ ...weight, fixed_by_brief: true }, '0.8', false, /brief fixes/],
  ] as const)('names the reason (%#)', (parameter, text, locked, reason) => {
    expect(changeBlockedReason(parameter, text, locked)).toMatch(reason);
  });
});

describe('names and labels', () => {
  it('refuses unusable and used names', () => {
    expect(nameBlockedReason('frequency-9', ['frequency'])).toBeNull();
    expect(nameBlockedReason('frequency', ['frequency'])).toMatch(/already used/);
    for (const bad of ['', 'Has Space', '-x', 'a'.repeat(41)]) expect(nameBlockedReason(bad, [])).toMatch(/lower-case/);
  });
  it('states unit, range and default', () => expect(parameterHint(cycles)).toContain('6, 9, 12 cycles per canvas width. Default 6.'));
  it('turns region ids into words', () => {
    expect(['letter-3-e', 'carrier-07', 'exact-copy', 'other'].map(regionLabel)).toEqual(['Letter 3: E', 'Line 8', 'Small title', 'other']);
  });
});

describe('what a rebuild showed', () => {
  const levels = { R1_stored_bytes: 'PASS', R2_stored_scene: 'PASS', R3_recipe_only: 'PASS' } as const;
  const rendered = { status: 'PASS', difference: 0, png_identical: true } as const;
  it('never calls a blocked or different rebuild verified', () => {
    expect(rebuildMessage({ status: 'VERIFIED', levels, rendered })).toBe('Rebuilt independently and verified.');
    expect(rebuildMessage({ status: 'BLOCKED', levels, rendered })).toMatch(/nothing was checked or recorded/);
    expect(rebuildMessage({ status: 'FAILED', levels, rendered })).toBe('Not verified: the new preview looks different from the stored one.');
    expect(rebuildMessage({ status: 'FAILED', levels: { ...levels, R3_recipe_only: 'FAIL' }, rendered })).toMatch(/recipe alone/);
  });
  it('does not blame the renderer or the recipe when the rebuild never answered', () => {
    const unanswered = { ...levels, R3_recipe_only: 'NOT_RUN' } as const;
    const nothing = { status: 'NOT_RUN', difference: null, png_identical: false } as const;
    expect(rebuildMessage({ status: 'BLOCKED', levels: unanswered, rendered: nothing }), 'the renderer was blamed for a rebuild that never answered')
      .toBe('The rebuild did not finish, so nothing was recorded and the earlier result still stands. Try again.');
    expect(rebuildMessage({ status: 'FAILED', levels: { ...unanswered, R2_stored_scene: 'FAIL' }, rendered: nothing }))
      .toBe('Not verified: the stored drawing plan gives a different drawing.');
  });
});
