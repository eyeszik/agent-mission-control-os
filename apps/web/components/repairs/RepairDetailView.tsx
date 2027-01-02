"use client";

import { useState, type Ref } from 'react';
import type { RepairCi, RepairDetail } from '@amc/shared';
import { approvalObstacle, targetOf, type Submission, type Target } from '../../lib/repairs/decision';
import { evidenceOf } from '../../lib/repairs/evidence';
import { readPatch } from '../../lib/repairs/patch';
import { SOURCE_WORDS, STAGE_WORDS, checkName, checkWords, failureTitle, limitWords, plural, reasonWords, when } from '../../lib/repairs/words';
import { labelOf } from '../../lib/agency/status';
import { Badge, KeyValue, focusRing } from '../agency/ui';
import { EvidenceSpine, Excerpt, Patch, Section } from './parts';
import { RepairDecision, type DecisionActions } from './RepairDecision';

function Heading({ repair, titleRef }: { repair: RepairDetail; titleRef: Ref<HTMLHeadingElement> }) {
  const stage = STAGE_WORDS[repair.stage];
  const obstacle = repair.stage === 'DECISION_NEEDED' ? approvalObstacle(repair) : null;
  return (
    <header className="flex flex-col gap-3 px-4 py-6 sm:px-6">
      <div className="flex flex-wrap items-center gap-2"><Badge tone={stage.tone} label={stage.label} /><span className="text-sm text-fg">Reported by {SOURCE_WORDS[repair.source]}</span></div>
      <h2 ref={titleRef} tabIndex={-1} className={`scroll-mt-20 break-words text-h3 font-semibold text-fg-strong ${focusRing}`}>{failureTitle(repair.check_id)}</h2>
      <p className="line-clamp-3 max-w-full break-words font-mono text-sm text-fg-strong">{repair.report.message.text}</p>
      <p className="max-w-prose text-sm text-fg-strong">{obstacle ?? stage.next}</p>
      <KeyValue items={[
        ['Repair', <span key="i" className="break-all font-mono text-xs">{repair.job_id}</span>],
        ['Reported', when(repair.created_at)], ['Last change', when(repair.updated_at)],
      ]} />
      {repair.stage === 'DECISION_NEEDED' && <a href="#repair-decision" className={`self-start text-sm font-medium text-fg-strong underline underline-offset-4 md:hidden ${focusRing}`}>Go to the decision</a>}
    </header>
  );
}

function Cause({ repair }: { repair: RepairDetail }) {
  const attempt = [...repair.attempts].reverse().find((a) => a.hypothesis);
  if (!attempt?.hypothesis) return <p className="text-sm text-fg">No cause is recorded.</p>;
  return (
    <div className="flex flex-col gap-2">
      <Excerpt value={attempt.hypothesis} label="Likely cause" />
      <p className="text-xs text-fg">Inferred in attempt {attempt.number}. {attempt.status === 'PASSED' ? 'The checks tested the change, not this explanation.' : 'That attempt did not pass, so treat this as a guess.'}</p>
    </div>
  );
}

function Checks({ repair }: { repair: RepairDetail }) {
  const result = repair.evidence.validation;
  if (!result) return null;
  return (
    <table className="w-full text-left text-sm">
      <caption className="sr-only">Results of the independent re-run</caption>
      <thead><tr className="border-b border-line text-xs text-fg"><th scope="col" className="py-2 pr-3 font-normal">Check</th><th scope="col" className="py-2 pr-3 font-normal">Before</th><th scope="col" className="py-2 font-normal">With the change</th></tr></thead>
      <tbody>
        {Object.entries(result.after).map(([check, after]) => {
          const [was, now] = [checkWords(result.before[check]), checkWords(after)];
          return (
            <tr key={check} className="border-b border-line">
              <th scope="row" className="break-all py-2 pr-3 font-mono text-xs font-normal text-fg-strong">{checkName(check)}</th>
              <td className="py-2 pr-3"><Badge tone={was.tone} label={was.label} /></td><td className="py-2"><Badge tone={now.tone} label={now.label} /></td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function Impact({ repair, paths }: { repair: RepairDetail; paths: string[] }) {
  const others = repair.report.regression_checks.map(checkName);
  return (
    <>
      <KeyValue items={[
        ['Files that would change', <span key="f" className="break-all font-mono text-xs">{paths.join(', ')}</span>],
        ['Expected result', `${checkName(repair.check_id)} passes${others.length ? `, and ${others.join(', ')} still ${others.length === 1 ? 'passes' : 'pass'}` : ''}`],
      ]} />
      <Checks repair={repair} />
      <div>
        <h4 className="text-sm font-semibold text-fg-strong">Limits and unknowns</h4>
        <ul className="mt-1 list-disc pl-5 text-sm text-fg-strong">
          {repair.evidence.limits.map((limit) => <li key={limit}>{limitWords(limit)}</li>)}
          <li>Effects on anything these checks do not cover were not examined.</li>
        </ul>
      </div>
    </>
  );
}

function CiRun({ ci, branch }: { ci: RepairCi; branch: string | null }) {
  const run = <a href={ci.run_url} target="_blank" rel="noreferrer" className={`font-medium underline underline-offset-4 ${focusRing}`}>Run {ci.run_number} on GitHub<span className="sr-only"> (opens a new tab)</span></a>;
  return (
    <Section id="repair-ci" title="CI run" note={ci.passed_in_run ? `Closed because run ${ci.passed_in_run} passed.` : 'This is the newest finished run AMCOS has read. CI shortens long messages, so the run itself has the full output.'}>
      <KeyValue items={[
        ['Last failed in', run], ['First failed in', `Run ${ci.first_run_number}`], ['Branch', <span key="b" className="break-all font-mono text-xs">{branch}</span>],
        ['Jobs', ci.jobs.join(', ') || 'None recorded'],
      ]} />
      {ci.command && <p className="text-sm text-fg">To run this test file yourself, from the repository root:</p>}
      {ci.command && <Excerpt value={{ text: ci.command, hidden: false, cut: false }} label="Command to run this test file yourself" />}
    </Section>
  );
}

function Stopped({ repair }: { repair: RepairDetail }) {
  return (
    <Section id="repair-stopped" title="Why there is no repair to review">
      <ul className="list-disc pl-5 text-sm text-fg-strong">{(repair.reasons.length ? repair.reasons : ['No reason is recorded']).map((r) => <li key={r}>{repair.reasons.length ? reasonWords(r) : r}</li>)}</ul>
    </Section>
  );
}

function Proposal({ repair }: { repair: RepairDetail }) {
  const { proposal, state } = repair.evidence;
  if (!proposal) {
    const why = state === 'MISMATCH' ? 'The stored evidence does not match this approval, so it is not shown.' : 'Evidence unavailable. The stored file is missing, changed or unreadable, so the proposed change cannot be shown.';
    return <Section id="repair-proposal" title="Proposed change"><p role="alert" className="text-sm text-status-danger">{why}</p></Section>;
  }
  const files = readPatch(proposal.patch.text);
  return (
    <>
      <Section id="repair-proposal" title="Proposed change" note={`${plural(files.length, 'file')}, from attempt ${proposal.attempt}. This is the exact content the decision covers.`}>
        {proposal.patch.hidden && <p className="text-sm text-status-warning">Part of this change is hidden because it looks like a secret or personal data.</p>}
        <Patch files={files} />
      </Section>
      <Section id="repair-impact" title="Impact and verification"><Impact repair={repair} paths={files.map((f) => f.path)} /></Section>
    </>
  );
}

function Steps({ repair }: { repair: RepairDetail }) {
  return (
    <details>
      <summary className={`inline-flex min-h-11 cursor-pointer items-center text-sm font-medium text-fg-strong ${focusRing}`}>Show {plural(repair.history.length, 'recorded step')}</summary>
      <ol className="mt-2 flex flex-col divide-y divide-line">
        {repair.history.map((step, i) => (
          <li key={`${step.at}-${i}`} className="flex flex-wrap items-baseline gap-x-3 py-2 text-sm">
            <time dateTime={step.at} className="text-xs text-fg">{when(step.at)}</time>
            <span className="font-medium text-fg-strong">{labelOf(step.to_state)}</span><span className="min-w-0 break-words text-fg">{step.reason.text}</span>
          </li>
        ))}
      </ol>
    </details>
  );
}

// Focused controls scroll clear of the decision bar that stays at the bottom on wide screens (WCAG 2.4.11).
const CLEAR_OF_BAR = 'md:[&_:is(a,button,summary,pre,h3)]:scroll-mb-64';

/** Mounted once per repair, when its record is first on screen, so `reviewed` is the proposal this review began with. */
export function RepairDetailView({ repair, submission, actions, titleRef }:
  { repair: RepairDetail; submission: Submission | undefined; actions: DecisionActions; titleRef: Ref<HTMLHeadingElement> }) {
  const [reviewed, setReviewed] = useState<Target | null>(() => targetOf(repair));
  const entries = evidenceOf(repair);
  return (
    <article aria-label={`Repair for ${checkName(repair.check_id)}`} className={`min-w-0 ${CLEAR_OF_BAR}`}>
      <Heading repair={repair} titleRef={titleRef} />
      {repair.evidence.state === 'NOT_PRODUCED' && repair.stage !== 'WORKING' && <Stopped repair={repair} />}
      {repair.ci && <CiRun ci={repair.ci} branch={repair.branch} />}
      <Section id="repair-cause" title="Likely cause"><Cause repair={repair} /></Section>
      <Section id="repair-evidence" title="Evidence" note="These records belong to the whole repair. AMCOS does not record which one supports which statement."><EvidenceSpine entries={entries} /></Section>
      {repair.evidence.state !== 'NOT_PRODUCED' && <Proposal repair={repair} />}
      <Section id="repair-history" title="History"><Steps repair={repair} /></Section>
      <section aria-labelledby="repair-decision" className={`rounded-b-lg border-t border-line-strong bg-surface-raised px-4 py-4 sm:px-6 ${repair.stage === 'DECISION_NEEDED' ? 'md:sticky md:bottom-0' : ''}`}>
        <h3 id="repair-decision" tabIndex={-1} className={`mb-1 scroll-mt-20 text-sm font-semibold text-fg-strong ${focusRing}`}>Your decision</h3>
        <RepairDecision repair={repair} reviewed={reviewed} submission={submission} actions={actions} onReviewCurrent={() => setReviewed(targetOf(repair))} />
      </section>
    </article>
  );
}
