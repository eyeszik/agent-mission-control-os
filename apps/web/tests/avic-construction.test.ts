import type { AvicParameter } from '@amc/shared';
import { describe, expect, it } from 'vitest';
import { changeBlockedReason, nameBlockedReason, parameterHint, regionLabel } from '../lib/avic/construction';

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
