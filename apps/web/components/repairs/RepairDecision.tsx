"use client";

import { useEffect, useRef, useState } from 'react';
import type { RepairDetail } from '@amc/shared';
import { approvalObstacle, sameProposal, targetOf, type Decision, type Submission, type Target } from '../../lib/repairs/decision';
import { checkName, when } from '../../lib/repairs/words';
import { Button, Hash, focusRing } from '../agency/ui';

export const CONSEQUENCE: Record<Decision, string> = {
  approve: 'Approving records your agreement to this exact change. It does not edit, merge or deploy anything; a person still has to apply it.',
  reject: 'Rejecting records that this change should not be used. The check is not fixed, and AMCOS will not try to repair it again on its own.',
};
const VERB: Record<Decision, string> = { approve: 'Approve', reject: 'Reject' };

export type DecisionActions = {
  send: (target: Target, decision: Decision) => void;
  check: (target: Target, decision: Decision) => void;
  clear: (target: Target) => void;
};

/** What is stored, in the past tense. Shown only from a record that was read back. */
export function decidedText(repair: RepairDetail): string | null {
  const approval = repair.approval;
  if (approval?.status === 'stale') return 'This proposal was replaced, so it can no longer be decided.';
  if (approval?.status !== 'resolved' || !approval.decision) return null;
  const by = `${approval.reviewer ?? 'Unknown reviewer'}${approval.decided_at ? `, ${when(approval.decided_at)}` : ''}`;
  const follow = repair.acknowledged ? 'The repair controller has recorded the decision and closed this repair.' : 'The repair controller has not picked up the decision yet.';
  return approval.decision === 'approve'
    ? `Repair approved by ${by}. Execution has not started: AMCOS does not apply approved repairs. ${follow}`
    : `Repair rejected by ${by}. Nothing was changed. ${follow}`;
}

function Confirm({ repair, decision, onBack, onSend }: { repair: RepairDetail; decision: Decision; onBack: () => void; onSend: () => void }) {
  const heading = useRef<HTMLParagraphElement>(null);
  useEffect(() => { heading.current?.focus(); }, []);
  return (
    <div role="group" aria-labelledby="repair-confirm" onKeyDown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); onBack(); } }} className="flex flex-col gap-3">
      <p id="repair-confirm" ref={heading} tabIndex={-1} className={`text-sm font-semibold text-fg-strong ${focusRing}`}>
        {VERB[decision]} the repair for {checkName(repair.check_id)}, version {repair.approval?.artifact_version} (<Hash value={repair.approval?.content_hash} />)?
      </p>
      <p className="max-w-prose text-sm text-fg-strong">{CONSEQUENCE[decision]}</p>
      <div className="flex flex-wrap gap-2">
        <Button className="min-h-11" variant={decision === 'approve' ? 'strong' : 'danger'} onClick={onSend}>Confirm {decision === 'approve' ? 'approval' : 'rejection'}</Button>
        <Button className="min-h-11" variant="ghost" onClick={onBack}>Back</Button>
      </div>
    </div>
  );
}

function Choices({ repair, obstacle, onPick, focusOn }: { repair: RepairDetail; obstacle: string | null; onPick: (d: Decision) => void; focusOn: Decision | null }) {
  const approve = useRef<HTMLButtonElement>(null);
  const reject = useRef<HTMLButtonElement>(null);
  useEffect(() => { if (focusOn) (focusOn === 'approve' ? approve : reject).current?.focus(); }, [focusOn]);
  const { may_decide: may } = repair;
  if (!may.approve && !may.reject) return <p className="text-sm text-fg-strong">You can read this repair but not decide it. {may.reason ?? ''}</p>;
  return (
    <div className="flex flex-col gap-3 xl:flex-row xl:items-center xl:justify-between">
      <p className="max-w-prose text-sm text-fg-strong">
        {!may.approve ? `You cannot approve this repair: ${may.reason ?? 'the server does not allow it'}. You can still reject it.`
          : obstacle ? `${obstacle} You can still reject it.` : 'Approving does not edit, merge or deploy anything. You confirm on the next step.'}
      </p>
      <div className="flex shrink-0 flex-wrap gap-2">
        {may.approve && !obstacle && <Button ref={approve} className="min-h-11" variant="strong" onClick={() => onPick('approve')}>Approve repair</Button>}
        {may.reject && <Button ref={reject} className="min-h-11" variant="danger" onClick={() => onPick('reject')}>Reject repair</Button>}
      </div>
    </div>
  );
}

function Problem({ submission, target, actions }: { submission: Submission & { message: string }; target: Target; actions: DecisionActions }) {
  const { decision, message, phase } = submission;
  return (
    <div role="alert" className="flex flex-col gap-3">
      <p className="max-w-prose text-sm text-status-warning">{message}</p>
      <div className="flex flex-wrap gap-2">
        {phase === 'UNCONFIRMED' && <Button className="min-h-11" onClick={() => actions.check(target, decision)}>Check status</Button>}
        {phase === 'UNCONFIRMED' && <Button className="min-h-11" variant="ghost" onClick={() => actions.send(target, decision)}>Send the {decision === 'approve' ? 'approval' : 'rejection'} again</Button>}
        {phase === 'CHANGED' && <Button className="min-h-11" onClick={() => actions.clear(target)}>Show the current status</Button>}
      </div>
    </div>
  );
}

/** The decision for one repair. `reviewed` is the proposal the person started reading. */
export function RepairDecision({ repair, reviewed, submission, actions, onReviewCurrent }:
  { repair: RepairDetail; reviewed: Target | null; submission: Submission | undefined; actions: DecisionActions; onReviewCurrent: () => void }) {
  const [picked, setPicked] = useState<Decision | null>(null);
  const [cameBackFrom, setCameBackFrom] = useState<Decision | null>(null);
  const current = targetOf(repair);
  const decided = decidedText(repair);
  const status = useRef<HTMLParagraphElement>(null);
  const confirmed = submission?.phase === 'CONFIRMED';
  useEffect(() => { if (confirmed) status.current?.focus(); }, [confirmed]);

  if (submission && 'message' in submission && submission.phase !== 'REFUSED' && reviewed) return <Problem submission={submission} target={reviewed} actions={actions} />;
  if (submission?.phase === 'SENDING') return <p className="text-sm text-fg-strong">Sending your decision…</p>;
  if (submission?.phase === 'CONFIRMING' || (confirmed && !decided)) return <p className="text-sm text-fg-strong">Decision submitted. Confirming current state.</p>;
  if (decided) return <p ref={status} tabIndex={-1} className={`max-w-prose text-sm text-fg-strong ${focusRing}`}>{decided}</p>;
  if (!current || repair.stage !== 'DECISION_NEEDED') return <p className="text-sm text-fg-strong">There is nothing to decide for this repair.</p>;
  if (!sameProposal(reviewed, current)) {
    return (
      <div role="alert" className="flex flex-col items-start gap-3">
        <p className="text-sm text-status-warning">Proposal changed since this review began. Read the current one before you decide.</p>
        <Button className="min-h-11" onClick={onReviewCurrent}>Review the current proposal</Button>
      </div>
    );
  }
  if (picked) {
    return <Confirm repair={repair} decision={picked} onBack={() => { setCameBackFrom(picked); setPicked(null); }}
      onSend={() => { setPicked(null); actions.send(current, picked); }} />;
  }
  return (
    <div className="flex flex-col gap-3">
      {submission?.phase === 'REFUSED' && 'message' in submission && <p role="alert" className="text-sm text-status-danger">{submission.message}</p>}
      <Choices repair={repair} obstacle={approvalObstacle(repair)} onPick={setPicked} focusOn={cameBackFrom} />
    </div>
  );
}
