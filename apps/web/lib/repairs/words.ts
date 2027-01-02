import type { RepairAttempt, RepairDetail, RepairStage, RepairSummary } from '@amc/shared';
import type { Tone } from '../agency/status';

// How stored repair facts read on screen. The facts come from the server; an unknown code is shown as it is, never guessed.

export const STAGE_WORDS: Record<RepairStage, { label: string; tone: Tone; next: string }> = {
  DECISION_NEEDED: { label: 'Awaiting owner decision', tone: 'warning', next: 'A tested repair is ready for a person to approve or reject.' },
  WORKING: { label: 'Repair in progress', tone: 'info', next: 'AMCOS is still working on this. Nothing to decide yet.' },
  APPROVED: { label: 'Approved, not applied', tone: 'info', next: 'The approval is recorded. AMCOS has not changed any file.' },
  REJECTED: { label: 'Rejected', tone: 'neutral', next: 'The rejection is recorded. AMCOS has not changed any file.' },
  SUPERSEDED: { label: 'Proposal replaced', tone: 'warning', next: 'This proposal is out of date and can no longer be decided.' },
  BLOCKED: { label: 'Stopped: blocked', tone: 'danger', next: 'AMCOS could not continue. There is no repair to decide.' },
  NO_REPAIR: { label: 'No working repair', tone: 'danger', next: 'AMCOS did not find a repair that passed. A person needs to fix this.' },
  STOPPED: { label: 'Paused or stopped', tone: 'neutral', next: 'This repair was paused or stopped. There is nothing to decide.' },
  UNCONFIRMED: { label: 'Status not confirmed', tone: 'warning', next: 'The stored records do not agree, so the status cannot be confirmed.' },
  FAILING_IN_CI: { label: 'Failing in CI', tone: 'danger', next: 'A person needs to fix this. AMCOS cannot run this kind of check, so it has not tried a repair. It stays listed until CI passes on this branch.' },
  PASSING_AGAIN: { label: 'Passing again', tone: 'success', next: 'CI has passed on this branch since this was reported. There is nothing to do.' },
};

export const SOURCE_WORDS: Record<RepairSummary['source'], string> = { CI: 'CI', IDE: 'an editor', OPERATOR: 'a person' };

const REASON_WORDS: Record<string, string> = {
  CHECK_NEEDS_A_PERSON: 'AMCOS can only run standard-library unit tests safely, and this check is not one. Nothing was run or changed.',
  PASSED_IN_CI: 'CI passed on this branch, so this is closed.',
  REPRODUCED: 'AMCOS ran the check and saw it fail.',
  NO_AUTHORIZED_PROPOSER: 'Nothing is authorized to write a repair, so none was proposed.',
  FAILURE_NOT_REPRODUCED: 'The check did not fail when AMCOS ran it, so there is nothing to repair.',
  REGRESSION_CHECK_FAILS_AT_BASELINE: 'Another listed check already failed before any change, so a repair could not be judged.',
  SANDBOX_UNAVAILABLE: 'This server cannot run the check in isolation, so nothing was run.',
  REPAIR_DISABLED: 'Automatic repair is switched off on this server.',
  HALTED_OR_UNKNOWN: 'Repairs are halted, or the halt switch could not be read.',
  POLICY_CHANGED_SINCE_SUBMISSION: 'The repair rules changed after this failure was reported.',
  MODEL_WRITTEN_CODE_NOT_AUTHORIZED_IN_SANDBOX: 'Code written by a model is not authorized to run here.',
  ATTEMPTS_EXHAUSTED: 'Every allowed attempt was used and none of them passed.',
  BASELINE_DRIFT: 'The source no longer matches what was recorded when the failure was reported.',
};

/** A failed run is stored as `RENDER_FAILED:<code>; <attempt>; <attempt>`. The attempts are listed with the evidence. */
export function reasonWords(reason: string): string {
  const [code] = reason.replace(/^RENDER_FAILED:/, '').split(';');
  return REASON_WORDS[code.trim()] ?? `Recorded reason: ${reason}`;
}

const LIMIT_WORDS: Record<string, string> = {
  'stdlib unittest checks only': 'Only Python standard-library unit tests were run.',
  'not merged, deployed or run in CI': 'The change has not been merged, deployed or run in CI.',
};

export const limitWords = (limit: string): string => LIMIT_WORDS[limit] ?? limit;

const ATTEMPT_WORDS: Record<string, { label: string; tone: Tone }> = {
  PASSED: { label: 'Checks passed', tone: 'success' },
  CHECKS_FAILED: { label: 'Checks failed', tone: 'danger' },
  PATCH_REJECTED: { label: 'Change refused', tone: 'danger' },
  PROVIDER_FAILED: { label: 'No answer received', tone: 'danger' },
  RESULT_REJECTED: { label: 'Answer refused', tone: 'danger' },
  NO_PATCH: { label: 'No change proposed', tone: 'neutral' },
};

/** An attempt without a stored result was interrupted or is still running; it is never worded as a result. */
export function attemptWords(attempt: RepairAttempt): { label: string; tone: Tone } {
  if (!attempt.status) return { label: 'No result recorded', tone: 'warning' };
  return ATTEMPT_WORDS[attempt.status] ?? { label: attempt.status, tone: 'neutral' };
}

const CHECK_WORDS: Record<string, { label: string; tone: Tone }> = {
  PASS: { label: 'Passed', tone: 'success' }, FAIL: { label: 'Failed', tone: 'danger' },
};

export function checkWords(result: string | undefined): { label: string; tone: Tone } {
  if (!result) return { label: 'Not recorded', tone: 'neutral' };
  return CHECK_WORDS[result] ?? { label: result, tone: 'warning' };
}

/** The module or file a check lives in. CI jobs that failed without naming a test share one entry per branch. */
export const checkName = (checkId: string): string =>
  (checkId.startsWith('workflow:') ? 'CI jobs that named no test' : checkId.replace(/^(unittest|pytest|playwright):/, ''));
export const failureTitle = (checkId: string): string =>
  (checkId.startsWith('workflow:') ? checkName(checkId) : `Failure in ${checkName(checkId)}`);
export const shortId = (jobId: string): string => jobId.slice(0, 12);
export const when = (iso: string): string => new Date(iso).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
export const plural = (n: number, one: string, many = `${one}s`): string => `${n} ${n === 1 ? one : many}`;

export function wasReproduced(repair: Pick<RepairDetail, 'attempts' | 'reasons'>): boolean {
  return repair.attempts.length > 0 || repair.reasons.includes('REPRODUCED');
}

export const QUEUE_GROUPS = {
  all: { label: 'All repairs', stages: null },
  decide: { label: 'Awaiting decision', stages: ['DECISION_NEEDED'] },
  ci: { label: 'Failing in CI', stages: ['FAILING_IN_CI'] },
  stopped: { label: 'Stopped or unclear', stages: ['BLOCKED', 'NO_REPAIR', 'STOPPED', 'UNCONFIRMED', 'SUPERSEDED'] },
  working: { label: 'In progress', stages: ['WORKING'] },
  decided: { label: 'Decided or closed', stages: ['APPROVED', 'REJECTED', 'PASSING_AGAIN'] },
} as const satisfies Record<string, { label: string; stages: readonly RepairStage[] | null }>;
export type QueueGroup = keyof typeof QUEUE_GROUPS;

export const inGroup = (item: RepairSummary, group: QueueGroup): boolean => {
  const stages: readonly RepairStage[] | null = QUEUE_GROUPS[group].stages;
  return stages === null || stages.includes(item.stage);
};

export function findRepairs(items: readonly RepairSummary[], group: QueueGroup, query: string): RepairSummary[] {
  const wanted = query.trim().toLowerCase();
  return items.filter((item) => inGroup(item, group)
    && [item.job_id, item.check_id, item.message.text, item.branch ?? '', ...item.files].some((text) => text.toLowerCase().includes(wanted)));
}
