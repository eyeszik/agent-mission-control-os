import type { RepairDetail } from '@amc/shared';
import { ServiceError } from '../api/client';

// Sending a decision and finding out what was really recorded. Success is only ever claimed from a fresh read of the
// stored approval, never from the response to the request.

export type Decision = 'approve' | 'reject';

/** What the decision is about, copied when the person confirms, so a later change of selection cannot redirect it. */
export type Target = { projectId: string; jobId: string; approvalId: string; contentHash: string };

export type Submission =
  | { phase: 'SENDING' | 'CONFIRMING' | 'CONFIRMED'; decision: Decision }
  | { phase: 'REFUSED' | 'CHANGED' | 'UNCONFIRMED'; decision: Decision; message: string };

export type DecisionApi = {
  decide: (approvalId: string, decision: Decision, key: string) => Promise<unknown>;
  read: (projectId: string, jobId: string) => Promise<RepairDetail>;
};

export function targetOf(repair: RepairDetail): Target | null {
  if (!repair.approval) return null;
  return { projectId: repair.project_id, jobId: repair.job_id, approvalId: repair.approval.approval_id, contentHash: repair.approval.content_hash };
}

export const sameProposal = (a: Target | null, b: Target | null): boolean =>
  a?.approvalId === b?.approvalId && a?.contentHash === b?.contentHash;

/** Why this screen will not offer approval, or null. Rejecting needs no evidence, so it is not affected. */
export function approvalObstacle(repair: RepairDetail): string | null {
  const { evidence } = repair;
  if (evidence.state === 'MISMATCH') return 'The stored evidence is not the evidence this approval is for, so it is not shown and cannot be approved here.';
  if (evidence.state !== 'VERIFIED' || !evidence.proposal) return 'Evidence unavailable. The stored evidence could not be read back, so there is nothing to approve.';
  const { hidden, cut } = evidence.proposal.patch;
  if (hidden) return 'Part of this change is hidden because it looks like a secret or personal data. A change you cannot read in full cannot be approved here.';
  return cut ? 'This change is too long to show in full, so it cannot be approved here.' : null;
}

const past = (decision: Decision): string => (decision === 'approve' ? 'approved' : 'rejected');

/** A refusal is definite only when the server answered with a reason of its own; 409 can also mean "still being decided". */
function refusalOf(error: unknown): string | null {
  const definite = error instanceof ServiceError && error.status >= 400 && error.status < 500 && error.status !== 409 && error.status !== 408;
  return definite ? error.message : null;
}

function readBack(target: Target, decision: Decision, repair: RepairDetail, refusal: string | null): Submission {
  const approval = repair.approval;
  if (!approval || !sameProposal(target, targetOf(repair)) || approval.status === 'stale') {
    return { phase: 'CHANGED', decision, message: 'Your decision was not recorded. The proposal changed since this review began.' };
  }
  if (approval.status === 'resolved' && approval.decision === decision) return { phase: 'CONFIRMED', decision };
  if (approval.status === 'resolved' && approval.decision) {
    return { phase: 'CHANGED', decision, message: `Your decision was not recorded. ${approval.reviewer ?? 'Someone else'} already ${past(approval.decision)} this repair.` };
  }
  if (refusal) return { phase: 'REFUSED', decision, message: `The server refused this decision, and nothing was recorded: ${refusal}` };
  return { phase: 'UNCONFIRMED', decision, message: 'No decision is recorded yet, but your request may still arrive. Check again, or send it again: it cannot be counted twice.' };
}

export async function confirmDecision(target: Target, decision: Decision, api: DecisionApi, refusal: string | null = null): Promise<Submission> {
  try {
    return readBack(target, decision, await api.read(target.projectId, target.jobId), refusal);
  } catch {
    // Not knowing is the finding: it is shown, and the person can check again.
    return { phase: 'UNCONFIRMED', decision, message: 'Decision could not be confirmed. The current status could not be read. Check again before deciding.' };
  }
}

export async function sendDecision(target: Target, decision: Decision, key: string, api: DecisionApi, onPhase: (s: Submission) => void): Promise<Submission> {
  onPhase({ phase: 'SENDING', decision });
  let refusal: string | null = null;
  try {
    await api.decide(target.approvalId, decision, key);
  } catch (error) {
    refusal = refusalOf(error); // whatever went wrong, the stored record is read next and decides what is said
  }
  onPhase({ phase: 'CONFIRMING', decision });
  const outcome = await confirmDecision(target, decision, api, refusal);
  onPhase(outcome);
  return outcome;
}
