import type { AvicParameter, AvicReconstruction } from '@amc/shared';

/**
 * Why a parameter change cannot be sent yet, or null when it can.
 *
 * Pure for the same reason as `compileBlockedReason`: a disabled control states its reason, and the
 * reasons are asserted without a browser. The server decides again; this only saves a round trip.
 */
export function changeBlockedReason(parameter: AvicParameter, text: string, locked: boolean): string | null {
  const value = Number(text);
  if (locked) return `${parameterLabel(parameter.name)} is locked. Unlock it to change it.`;
  if (text.trim() === '' || !Number.isFinite(value)) return 'Enter a number.';
  if (parameter.choices && !parameter.choices.includes(value)) return `Choose one of ${parameter.choices.join(', ')}.`;
  if ((parameter.minimum !== null && value < parameter.minimum) || (parameter.maximum !== null && value > parameter.maximum)) {
    return `Enter a value from ${parameter.minimum} to ${parameter.maximum}.`;
  }
  if (value === parameter.value) return 'This is the current value.';
  if (parameter.fixed_by_brief) return 'The brief fixes this value. Change the brief to change it.';
  return null;
}

/** Why a name cannot be used for an alternative, or null when it can. Mirrors the server's asset id rule. */
export function nameBlockedReason(name: string, taken: readonly string[]): string | null {
  if (!/^[a-z0-9][a-z0-9-]{0,39}$/.test(name)) return 'Use lower-case letters, digits and hyphens, up to 40 characters.';
  return taken.includes(name) ? 'That name is already used in this project.' : null;
}

const LABELS: Record<AvicParameter['name'], string> = {
  cycles: 'Frequency', amplitude: 'Wave height', phase: 'Wave start', band_ratio: 'Letter weight',
};

export const parameterLabel = (name: AvicParameter['name']): string => LABELS[name];

/** The allowed range in words, with its unit. */
export function parameterHint(parameter: AvicParameter): string {
  const range = parameter.choices ? parameter.choices.join(', ') : `${parameter.minimum} to ${parameter.maximum}`;
  return `${parameter.meaning}. Allowed: ${range} ${parameter.unit}. Default ${parameter.default}.`;
}

const REGION_WORDS: Record<string, string> = {
  background: 'Background', field: 'Margins', 'exact-copy': 'Small title', 'parameter-line': 'Parameter line',
};

/** `letter-3-e` -> `Letter 3: E`, `carrier-07` -> `Line 8`. */
export function regionLabel(regionId: string): string {
  const letter = /^letter-(\d+)-([a-z])$/.exec(regionId);
  if (letter) return `Letter ${letter[1]}: ${letter[2].toUpperCase()}`;
  const line = /^carrier-(\d+)$/.exec(regionId);
  return line ? `Line ${Number(line[1]) + 1}` : REGION_WORDS[regionId] ?? regionId;
}

const LEVELS: Record<keyof AvicReconstruction['levels'], string> = {
  R1_stored_bytes: 'the stored files do not match their records', R2_stored_scene: 'the stored drawing plan gives a different drawing',
  R3_recipe_only: 'the recipe alone gives a different drawing',
};

/** What a rebuild showed, in words. A blocked rebuild proves nothing and leaves the earlier result in place. */
export function rebuildMessage(result: Pick<AvicReconstruction, 'status' | 'levels' | 'rendered'>): string {
  if (result.status === 'VERIFIED') return 'Rebuilt independently and verified.';
  if (result.status === 'BLOCKED' && result.levels.R3_recipe_only === 'NOT_RUN') {
    return 'The rebuild did not finish, so nothing was recorded and the earlier result still stands. Try again.';
  }
  if (result.status === 'BLOCKED') return 'The renderer was not available, so nothing was checked or recorded. Try again.';
  const failed = (Object.keys(LEVELS) as (keyof typeof LEVELS)[]).filter((k) => result.levels[k] === 'FAIL').map((k) => LEVELS[k]);
  if (failed.length === 0) failed.push('the new preview looks different from the stored one');
  return `Not verified: ${failed.join('; ')}.`;
}
