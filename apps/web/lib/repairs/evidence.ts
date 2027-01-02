import type { RepairAttempt, RepairDetail, RepairText } from '@amc/shared';
import type { Tone } from '../agency/status';
import { SOURCE_WORDS, attemptWords, wasReproduced } from './words';

// The evidence trail of one repair, in the order it was made. Each entry says what kind of claim it is.

export type EvidenceKind = 'REPORTED' | 'OBSERVED' | 'VERIFIED';
export type EvidenceEntry = {
  id: string;
  kind: EvidenceKind;
  title: string;
  state: { label: string; tone: Tone };
  source: string;
  at: string | null;
  facts: [string, string][];
  excerpt: RepairText | null;
};

export const KIND_WORDS: Record<EvidenceKind, { label: string; meaning: string }> = {
  REPORTED: { label: 'Reported', meaning: 'Sent in by someone or something else' },
  OBSERVED: { label: 'Observed', meaning: 'Recorded while AMCOS worked' },
  VERIFIED: { label: 'Verified', meaning: 'Checked again from the source, apart from the attempt' },
};

function reported(repair: RepairDetail): EvidenceEntry {
  const notSeen = repair.reasons.includes('FAILURE_NOT_REPRODUCED');
  const state: EvidenceEntry['state'] = wasReproduced(repair) ? { label: 'Reproduced by AMCOS', tone: 'success' }
    : repair.ci ? { label: 'Not run by AMCOS', tone: 'neutral' }
    : { label: notSeen ? 'Did not reproduce' : 'Not reproduced yet', tone: 'warning' };
  return {
    id: 'report', kind: 'REPORTED', title: 'Failure report', state, at: repair.created_at,
    source: `Reported by ${SOURCE_WORDS[repair.source]}, submitted by ${repair.report.submitted_by}`,
    facts: [['Record', repair.report.event_id], ['Source revision', repair.report.baseline_sha]], excerpt: repair.report.message,
  };
}

const observed = (attempt: RepairAttempt): EvidenceEntry => ({
  id: `attempt-${attempt.number}`, kind: 'OBSERVED', title: `Attempt ${attempt.number}`, state: attemptWords(attempt),
  source: 'Repair controller, in a scratch copy', at: attempt.finished_at ?? attempt.started_at,
  facts: attempt.code ? [['Result code', attempt.code]] : [], excerpt: attempt.output,
});

function verified({ evidence }: RepairDetail): EvidenceEntry[] {
  if (!evidence.validation) return [];
  const passed = evidence.validation.verdict === 'PASS';
  return [{
    id: 'verification', kind: 'VERIFIED', title: 'Independent re-run', source: evidence.validation.verifier, at: null, excerpt: null,
    state: passed ? { label: 'Passed', tone: 'success' } : { label: evidence.validation.verdict, tone: 'danger' },
    facts: [['Evidence file', `${evidence.artifact_id ?? ''} version ${evidence.version ?? ''}`.trim()], ['Content hash', evidence.content_hash ?? '']],
  }];
}

export const evidenceOf = (repair: RepairDetail): EvidenceEntry[] => [reported(repair), ...repair.attempts.map(observed), ...verified(repair)];
