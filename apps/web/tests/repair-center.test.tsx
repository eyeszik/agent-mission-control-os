import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
import { RepairDetailSchema, RepairQueueSchema, type RepairDetail } from '@amc/shared';
import { RepairDetailView } from '../components/repairs/RepairDetailView';
import { ServiceError } from '../lib/api/client';
import { addressAfterSignIn } from '../lib/auth/returnTo';
import { approvalObstacle, confirmDecision, sendDecision, targetOf, type DecisionApi, type Submission, type Target } from '../lib/repairs/decision';
import { evidenceOf } from '../lib/repairs/evidence';
import { readPatch } from '../lib/repairs/patch';
import { STAGE_WORDS, failureTitle, findRepairs, reasonWords } from '../lib/repairs/words';

// Recorded from the real API by services/langgraph/tests/test_repair_view.py.
const recorded = JSON.parse(readFileSync(join(__dirname, '../../../packages/shared/tests/fixtures/repairs.json'), 'utf-8'));
const waiting = RepairDetailSchema.parse(recorded.waiting);
const approved = RepairDetailSchema.parse(recorded.approved);
const stopped = RepairDetailSchema.parse(recorded.stopped);
const failing = RepairDetailSchema.parse(recorded.failing_in_ci);
const target = targetOf(waiting) as Target;
const clear = { hidden: false, cut: false };

const view = (repair: RepairDetail, submission?: Submission): string => renderToStaticMarkup(
  <RepairDetailView repair={repair} submission={submission} titleRef={null} actions={{ send: vi.fn(), check: vi.fn(), clear: vi.fn() }} />);
const withEvidence = (change: Partial<RepairDetail['evidence']>): RepairDetail => ({ ...waiting, evidence: { ...waiting.evidence, ...change } });
const withApproval = (change: Partial<NonNullable<RepairDetail['approval']>>): RepairDetail =>
  ({ ...waiting, approval: { ...(waiting.approval as NonNullable<RepairDetail['approval']>), ...change } });

function server(decide: DecisionApi['decide'], read: () => Promise<RepairDetail>): DecisionApi {
  return { decide: vi.fn(decide), read: vi.fn(read) };
}
const refuse = (status: number, message = 'no'): (() => Promise<never>) => () => Promise.reject(new ServiceError(status, 'TEST', message));

describe('sending a decision', () => {
  it('claims success only after reading the stored decision back', async () => {
    const api = server(async () => ({ decision: 'approve' }), async () => approved);
    const phases: string[] = [];
    await sendDecision(target, 'approve', 'key-1', api, (s) => phases.push(s.phase));
    expect(phases).toEqual(['SENDING', 'CONFIRMING', 'CONFIRMED']);
    expect(api.decide).toHaveBeenCalledWith(target.approvalId, 'approve', 'key-1');
    expect(api.read).toHaveBeenCalledWith(target.projectId, target.jobId);
  });

  it.each([
    ['the response was lost but the decision was stored', refuse(0), async () => approved, 'CONFIRMED'],
    ['the server said yes but nothing is stored', async () => ({}), async () => waiting, 'UNCONFIRMED'],
    ['neither request was answered', refuse(0), refuse(0), 'UNCONFIRMED'],
    ['the server failed and nothing is stored', refuse(503), async () => waiting, 'UNCONFIRMED'],
    ['another request is still being decided', refuse(409), async () => waiting, 'UNCONFIRMED'],
    ['the server refused', refuse(403, 'reviewer role required'), async () => waiting, 'REFUSED'],
    ['someone else rejected it first', refuse(409), async () => withApproval({ status: 'resolved', decision: 'reject', reviewer: 'sam' }), 'CHANGED'],
    ['the proposal was replaced', refuse(409), async () => withApproval({ status: 'stale' }), 'CHANGED'],
    ['the record now holds another proposal', async () => ({}), async () => withApproval({ status: 'resolved', decision: 'approve', content_hash: 'f'.repeat(64) }), 'CHANGED'],
  ] as const)('when %s', async (_name, decide, read, phase) => {
    expect((await sendDecision(target, 'approve', 'k', server(decide, read), () => undefined)).phase).toBe(phase);
  });

  it('names who decided first', async () => {
    const api = server(refuse(409), async () => withApproval({ status: 'resolved', decision: 'reject', reviewer: 'sam' }));
    expect(await sendDecision(target, 'approve', 'k', api, () => undefined)).toMatchObject({ message: expect.stringContaining('sam already rejected') });
  });

  it('checking again never sends a decision', async () => {
    const api = server(async () => ({}), async () => approved);
    expect((await confirmDecision(target, 'approve', api)).phase).toBe('CONFIRMED');
    expect(api.decide).not.toHaveBeenCalled();
  });
});

describe('what may be approved here', () => {
  it('allows approval only of a change that was verified and is fully visible', () => {
    const proposal = waiting.evidence.proposal as NonNullable<RepairDetail['evidence']['proposal']>;
    expect(approvalObstacle(waiting)).toBeNull();
    for (const blocked of [
      withEvidence({ state: 'MISMATCH', proposal: null, validation: null }), withEvidence({ state: 'UNAVAILABLE', proposal: null, validation: null }),
      withEvidence({ proposal: { ...proposal, patch: { text: 'x', hidden: true, cut: false } } }),
      withEvidence({ proposal: { ...proposal, patch: { text: 'x', hidden: false, cut: true } } }),
    ]) {
      expect(approvalObstacle(blocked)).toBeTruthy();
      expect(view(blocked)).not.toContain('Approve repair');
      expect(view(blocked)).toContain('Reject repair');
      expect(view(blocked)).not.toContain(STAGE_WORDS.DECISION_NEEDED.next); // the heading may not invite an approval
    }
  });
});

describe('the detail', () => {
  it('shows the failure, evidence, exact change, limits and both choices', () => {
    const html = view(waiting);
    for (const text of ['Failure in test_add', 'AssertionError: -1 != 5', 'Reproduced by AMCOS', 'Independent re-run', 'return a + b', 'Not recorded',
      'has not been merged, deployed or run in CI', 'AMCOS does not record which one supports which statement', 'Approve repair', 'Reject repair']) expect(html).toContain(text);
  });

  it('says an approval is recorded without saying the change was applied', () => {
    const html = view(approved);
    expect(html).toContain('Repair approved by owner-1');
    expect(html).toContain('Execution has not started');
    expect(html).toContain('has not picked up the decision yet');
    expect(html).not.toContain('Approve repair');
  });

  it('explains a repair that stopped and offers nothing to decide', () => {
    const html = view(stopped);
    expect(html).toContain('The check did not fail when AMCOS ran it');
    expect(html).toContain('There is nothing to decide');
    expect(html).not.toContain('Reject repair');
  });

  it('tells a person without authority why', () => {
    const html = view({ ...waiting, may_decide: { approve: false, reject: false, reason: 'reviewer role required' } });
    expect(html).toContain('not decide it. reviewer role required');
    expect(html).not.toContain('Reject repair');
  });

  it.each([['SENDING', 'Sending your decision'], ['CONFIRMING', 'Confirming current state']] as const)('offers no second send while %s', (phase, text) => {
    const html = view(waiting, { phase, decision: 'approve' });
    expect(html).toContain(text);
    expect(html).not.toMatch(/Approve repair|Reject repair/);
  });

  it('offers a check, not a claim, when the outcome is unknown', () => {
    const html = view(waiting, { phase: 'UNCONFIRMED', decision: 'approve', message: 'Decision could not be confirmed.' });
    expect(html).toContain('Check status');
    expect(html).not.toMatch(/Approve repair|Repair approved/);
  });

  it('never renders reported text as markup', () => {
    const html = view({ ...waiting, report: { ...waiting.report, message: { text: '<img src=x onerror=alert(1)>', ...clear } } });
    expect(html).not.toContain('<img');
    expect(html).toContain('&lt;img src=x');
  });
});

describe('evidence, patch and queue', () => {
  it('keeps reported, observed and verified records apart', () => {
    expect(evidenceOf(waiting).map((e) => e.kind)).toEqual(['REPORTED', 'OBSERVED', 'VERIFIED']);
    expect(evidenceOf(stopped)).toMatchObject([{ kind: 'REPORTED', state: { label: 'Did not reproduce' } }]);
  });

  it('does not call an interrupted attempt a result', () => {
    const interrupted = { ...waiting, attempts: [{ ...waiting.attempts[0], status: null, code: null, output: null, finished_at: null }] };
    expect(evidenceOf(interrupted)[1].state.label).toBe('No result recorded');
  });

  it('reads a removed line that looks like a header as content', () => {
    const [file, ...rest] = readPatch('--- a/q.sql\n+++ b/q.sql\n@@ -1,2 +1,2 @@\n--- old note\n+-- new note\n select 1\n');
    expect(rest).toEqual([]);
    expect(file).toMatchObject({ path: 'q.sql', added: 1, removed: 1 });
    expect(file.lines.map((l) => l.kind)).toEqual(['hunk', 'remove', 'add', 'same']);
  });

  it('keeps every line of a patch it does not understand', () => {
    expect(readPatch('not a diff\nat all').flatMap((f) => f.lines.map((l) => l.text))).toEqual(['not a diff', 'at all']);
  });

  it('filters by group and by text', () => {
    const { items } = RepairQueueSchema.parse(recorded.queue);
    expect(findRepairs(items, 'decide', 'CALC.py')).toHaveLength(1);
    expect(findRepairs(items, 'working', '')).toHaveLength(0);
    expect(findRepairs(items, 'all', 'no such thing')).toHaveLength(0);
  });

  it('shows an unknown reason as recorded instead of guessing', () => {
    expect(reasonWords('SOMETHING_NEW')).toBe('Recorded reason: SOMETHING_NEW');
    expect(reasonWords('RENDER_FAILED:ATTEMPTS_EXHAUSTED; CHECKS_FAILED/FAIL; PROVIDER_FAILED/X')).toBe('Every allowed attempt was used and none of them passed.');
    expect(STAGE_WORDS.APPROVED.tone).not.toBe('success');
  });

  it('keeps the repair in the address through sign-in', () => {
    const from = { origin: 'https://a.test', search: `?next=${encodeURIComponent('/repairs?project=p&repair=r')}` } as Location;
    expect(addressAfterSignIn(from)).toBe('/repairs?project=p&repair=r');
  });
});

describe('a failure seen in CI', () => {
  it('links the run, gives the command, and never suggests a repair was tried', () => {
    const html = view(failing);
    expect(html).toContain('href="https://github.com/acme/site/actions/runs/7"');
    for (const text of ['Failing in CI', 'python -m pytest services/langgraph/tests/test_frre_w1.py -q', 'this check is not one', 'There is nothing to decide', 'Not run by AMCOS']) {
      expect(html).toContain(text);
    }
    for (const text of ['Not reproduced yet', 'Approve repair', 'could not continue']) expect(html).not.toContain(text);
  });

  it('says which run closed it', () => {
    const passed = { ...failing, stage: 'PASSING_AGAIN' as const, reasons: ['PASSED_IN_CI'], ci: { ...(failing.ci as NonNullable<RepairDetail['ci']>), passed_in_run: 9 } };
    expect(view(passed)).toContain('Closed because run 9 passed.');
    expect(view(passed)).toContain('so this is closed');
  });

  it('names jobs that gave no test, and can be filtered on', () => {
    expect(failureTitle('workflow:.github/workflows/ci.yml')).toBe('CI jobs that named no test');
    expect(failureTitle(failing.check_id)).toBe('Failure in services/langgraph/tests/test_frre_w1.py');
    const passed = { ...failing, stage: 'PASSING_AGAIN' as const };
    expect([findRepairs([failing, passed], 'ci', ''), findRepairs([failing, passed], 'stopped', ''), findRepairs([failing, passed], 'decided', 'MASTER')].map((r) => r.length)).toEqual([1, 0, 1]);
  });
});
