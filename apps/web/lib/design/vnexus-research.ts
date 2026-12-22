import type { ResearchInvalidation, ResearchRegeneration, ResearchSweep } from '@amc/shared';

// Reading the A13 research plan for an operator. Pure: the backend decides what is
// stale; this only names it, and never turns "nothing cited" into "verified".

export type ResearchHealth = 'STALE' | 'CURRENT' | 'NOTHING_CITED';

export function researchHealth(plan: ResearchRegeneration): ResearchHealth {
  if (plan.status === 'REGENERATION_REQUIRED') return 'STALE';
  return plan.checked === 0 ? 'NOTHING_CITED' : 'CURRENT';
}

const plural = (n: number, one: string, many = `${one}s`): string => `${n} ${n === 1 ? one : many}`;

export function healthSummary(plan: ResearchRegeneration): string {
  const health = researchHealth(plan);
  if (health === 'NOTHING_CITED') return 'No approved genome cites research, so there is nothing to check.';
  if (health === 'CURRENT') return `${plural(plan.checked, 'cited source')} checked, all still approved.`;
  const refs = new Set(plan.stale_evidence.map((s) => `${s.project_id}:${s.ref}`)).size;
  return `${refs} of ${plural(plan.checked, 'cited source')} no longer current.`;
}

const REASONS: Record<string, string> = {
  REVISED: 'The decision was revised after this genome version was approved.',
  MISSING: 'The source no longer exists or was withdrawn.',
  PROPOSED: 'The source is only proposed; nobody has approved it.',
};

export const staleReason = (status: string): string =>
  REASONS[status] ?? `The source is ${status.toLowerCase().replace(/_/g, ' ')}.`;

export function invalidationSummary(result: ResearchInvalidation): string {
  if (result.status === 'CURRENT') return 'Cited research is current; nothing was changed.';
  if (result.invalidated.length + result.review_required.length === 0) return 'No stored output needed invalidating.';
  return `${plural(result.invalidated.length, 'output')} invalidated, ${result.review_required.length} need review, `
    + `${plural(result.remediation_requests.length, 'edit request')} on record.`;
}

export function sweepSummary(sweep: ResearchSweep): string {
  const checked = `${plural(sweep.checked_brands, 'brand')} checked`;
  const skipped = sweep.skipped.length ? `, ${sweep.skipped.length} skipped` : '';
  if (sweep.results.length > 0) return `${checked}, ${sweep.results.length} citing stale research${skipped}.`;
  return sweep.status === 'CURRENT' ? `${checked}, none citing stale research.` : `${checked}${skipped}; the rest are current.`;
}
