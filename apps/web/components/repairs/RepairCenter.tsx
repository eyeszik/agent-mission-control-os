"use client";

import { ArrowLeft } from 'lucide-react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { RepairQueue, RepairSummary } from '@amc/shared';
import { newKey } from '../../lib/api/agencyOs';
import { resolveApproval } from '../../lib/api/approvals';
import { getRepair, getRepairs } from '../../lib/api/repairs';
import { confirmDecision, sendDecision, type Decision, type DecisionApi, type Submission, type Target } from '../../lib/repairs/decision';
import { QUEUE_GROUPS, SOURCE_WORDS, STAGE_WORDS, checkName, findRepairs, inGroup, plural, shortId, when, type QueueGroup } from '../../lib/repairs/words';
import { useAgencyStore } from '../../lib/stores/agencyStore';
import { Badge, Button, Empty, ErrorNote, Skeleton, focusRing, inputClass, useLoad } from '../agency/ui';
import type { DecisionActions } from './RepairDecision';
import { RepairDetailView } from './RepairDetailView';

const WIDE = '(min-width: 48rem)';
const api: DecisionApi = { decide: resolveApproval, read: getRepair };

/** Decisions in flight, kept above the selection: looking at another repair neither loses one nor lets it be sent twice. */
function useDecisions(): { submissions: Record<string, Submission>; actions: DecisionActions } {
  const refresh = useAgencyStore((s) => s.refresh);
  const [submissions, setSubmissions] = useState<Record<string, Submission>>({});
  const busy = useRef(new Set<string>());
  const keys = useRef(new Map<string, string>());
  const note = useCallback((target: Target, next: Submission) => setSubmissions((all) => ({ ...all, [target.approvalId]: next })), []);

  const once = useCallback(async (target: Target, work: () => Promise<Submission>) => {
    if (busy.current.has(target.approvalId)) return;
    busy.current.add(target.approvalId);
    try {
      const outcome = await work();
      if (outcome.phase === 'REFUSED') keys.current.delete(target.approvalId + outcome.decision);
    } finally {
      busy.current.delete(target.approvalId);
      refresh();
    }
  }, [refresh]);

  const actions = useMemo<DecisionActions>(() => ({
    send: (target: Target, decision: Decision) => void once(target, () => {
      const slot = target.approvalId + decision;
      const key = keys.current.get(slot) ?? newKey(); // the same key on a repeat, so the server counts it once
      keys.current.set(slot, key);
      return sendDecision(target, decision, key, api, (s) => note(target, s));
    }),
    check: (target: Target, decision: Decision) => void once(target, async () => {
      note(target, { phase: 'CONFIRMING', decision });
      const outcome = await confirmDecision(target, decision, api);
      note(target, outcome);
      return outcome;
    }),
    clear: (target: Target) => setSubmissions((all) => Object.fromEntries(Object.entries(all).filter(([id]) => id !== target.approvalId))),
  }), [once, note]);
  return { submissions, actions };
}

function QueueItem({ item, selected, onSelect }: { item: RepairSummary; selected: boolean; onSelect: (id: string) => void }) {
  const stage = STAGE_WORDS[item.stage];
  return (
    <li>
      <button type="button" id={`repair-${item.job_id}`} aria-current={selected ? 'true' : undefined} onClick={() => onSelect(item.job_id)}
        className={`flex w-full min-w-0 flex-col items-start gap-1.5 border-l-2 px-4 py-3 text-left ${focusRing} focus-visible:ring-inset ${selected ? 'border-fg-strong bg-surface-raised' : 'border-transparent hover:bg-surface-raised'}`}>
        <span className="max-w-full break-words text-sm font-semibold text-fg-strong">{checkName(item.check_id)}</span>
        <Badge tone={stage.tone} label={stage.label} />
        <span className="line-clamp-2 max-w-full break-words text-xs text-fg">{item.message.text}</span>
        <span className="max-w-full break-words text-xs text-fg">{[...item.files, item.artifact_id ? 'Evidence recorded' : 'No repair recorded'].join(' · ')}</span>
        <span className="max-w-full break-words text-xs text-fg">From {SOURCE_WORDS[item.source]}{item.branch && <> on <span className="break-all font-mono text-fg-strong">{item.branch}</span></>} · <time dateTime={item.updated_at}>{when(item.updated_at)}</time> · <span className="font-mono">{shortId(item.job_id)}</span></span>
      </button>
    </li>
  );
}

function Queue({ queue, selected, onSelect }: { queue: RepairQueue; selected: string | null; onSelect: (id: string) => void }) {
  const [query, setQuery] = useState('');
  const [group, setGroup] = useState<QueueGroup>('all');
  const found = findRepairs(queue.items, group, query);
  return (
    <div className="flex min-w-0 flex-col md:min-h-0">
      <div className="flex flex-col gap-3 border-b border-line p-4">
        <div className="flex flex-col gap-1"><label htmlFor="repair-search" className="text-xs text-fg">Search repairs</label>
          <input id="repair-search" type="search" value={query} onChange={(e) => setQuery(e.target.value)} className={`${inputClass} min-h-11`} /></div>
        <div className="flex flex-col gap-1"><label htmlFor="repair-group" className="text-xs text-fg">Show</label>
          <select id="repair-group" value={group} onChange={(e) => setGroup(e.target.value as QueueGroup)} className={`${inputClass} min-h-11`}>
            {Object.entries(QUEUE_GROUPS).map(([id, g]) => <option key={id} value={id}>{g.label} ({queue.items.filter((i) => inGroup(i, id as QueueGroup)).length})</option>)}
          </select></div>
      </div>
      <p role="status" className="sr-only">{plural(found.length, 'repair')} shown</p>
      {found.length === 0 && <div className="p-4"><Empty title="No repairs match"><Button variant="ghost" onClick={() => { setQuery(''); setGroup('all'); }}>Clear search and filter</Button></Empty></div>}
      <ul aria-label="Repairs, decisions first" className="flex flex-col divide-y divide-line md:overflow-y-auto">
        {found.map((item) => <QueueItem key={item.job_id} item={item} selected={item.job_id === selected} onSelect={onSelect} />)}
      </ul>
      {queue.total > queue.items.length && <p className="border-t border-line p-4 text-xs text-fg">Showing {queue.items.length} of {queue.total}: those awaiting a decision, then the newest, with closed ones last.</p>}
    </div>
  );
}

/** Keeps the address of /repairs in step with the selection, so a reload or a shared link opens the same repair. */
function rememberPlace(projectId: string, jobId: string | null): void {
  if (window.location.pathname !== '/repairs') return;
  const place = new URLSearchParams({ project: projectId, ...(jobId ? { repair: jobId } : {}) });
  window.history.replaceState(window.history.state, '', `/repairs?${place.toString()}`);
}

function useSelection(projectId: string, queue: RepairQueue | null): [string | null, (id: string | null) => void] {
  const [asked] = useState(() => useAgencyStore.getState().repairRef);
  const [selected, setSelected] = useState<string | null>(null);
  const started = useRef(false);
  const select = useCallback((id: string | null) => { setSelected(id); rememberPlace(projectId, id); }, [projectId]);
  useEffect(() => { useAgencyStore.setState({ repairRef: null }); }, []);
  useEffect(() => {
    if (!queue || started.current) return;
    started.current = true;
    const wanted = asked ? queue.items.find((i) => i.job_id === asked || i.artifact_id === asked)?.job_id ?? asked : null;
    const first = window.matchMedia(WIDE).matches ? queue.items[0]?.job_id ?? null : null;
    select(wanted ?? first);
  }, [queue, asked, select]);
  return [selected, select];
}

function Detail({ projectId, jobId, submissions, actions, onBack }:
  { projectId: string; jobId: string; submissions: Record<string, Submission>; actions: DecisionActions; onBack: () => void }) {
  const repair = useLoad(() => getRepair(projectId, jobId), [projectId, jobId]);
  const title = useRef<HTMLHeadingElement>(null);
  const loaded = repair.data !== null;
  useEffect(() => { if (loaded && !window.matchMedia(WIDE).matches) title.current?.focus(); }, [loaded]);
  return (
    <>
      <div className="border-b border-line p-2 md:hidden"><Button className="min-h-11" variant="ghost" onClick={onBack}><ArrowLeft aria-hidden="true" size={16} />All repairs</Button></div>
      {repair.error && <div className="p-4"><ErrorNote error={`${loaded ? 'This repair could not be refreshed, so what is shown may be out of date.' : 'This repair could not be loaded. Nothing was changed.'} (${repair.error})`} onRetry={repair.reload} /></div>}
      {!repair.data && !repair.error && <div className="p-6"><Skeleton lines={8} /></div>}
      {repair.data && <RepairDetailView repair={repair.data} titleRef={title} actions={actions} submission={repair.data.approval ? submissions[repair.data.approval.approval_id] : undefined} />}
    </>
  );
}

function summaryOf(queue: RepairQueue): string {
  const count = (group: QueueGroup): number => queue.items.filter((i) => inGroup(i, group)).length;
  const parts = [`${count('decide')} awaiting a decision`, `${count('ci')} failing in CI`, `${count('stopped')} stopped or unclear`, `${count('working')} in progress`];
  return `${parts.join(' · ')}${queue.total > queue.items.length ? ` (of the ${queue.items.length} listed)` : ''}`;
}

const ANNOUNCE: Record<Submission['phase'], string> = {
  SENDING: 'Sending your decision.', CONFIRMING: 'Decision submitted. Confirming current state.', CONFIRMED: 'Decision confirmed.', REFUSED: '', CHANGED: '', UNCONFIRMED: '',
};

function Workbench({ projectId }: { projectId: string }) {
  const queue = useLoad(() => getRepairs(projectId), [projectId]);
  const refresh = useAgencyStore((s) => s.refresh);
  const { submissions, actions } = useDecisions();
  const [selected, select] = useSelection(projectId, queue.data);
  const back = () => { const id = selected; select(null); setTimeout(() => document.getElementById(`repair-${id}`)?.focus(), 0); };
  const latest = Object.values(submissions).find((s) => s.phase === 'SENDING' || s.phase === 'CONFIRMING') ?? Object.values(submissions).at(-1);
  return (
    <div className="flex flex-col gap-6">
      <header className={`flex flex-wrap items-start justify-between gap-4 ${selected ? 'max-md:hidden' : ''}`}>
        <div className="min-w-0">
          <p className="text-h3 font-semibold text-fg-strong">Repair Center</p>
          <p className="mt-1 text-sm text-fg">Check what failed and what is proposed, then decide. Deciding never changes code by itself.</p>
          {queue.data && queue.data.total > 0 && <p className="mt-2 text-sm text-fg-strong">{summaryOf(queue.data)}</p>}
          {queue.data?.mode === 'disabled' && <p className="mt-1 text-sm text-fg">Automatic repair is switched off on this server. Recorded repairs can still be read and decided.</p>}
        </div>
        <div className="flex items-center gap-3">
          {queue.data && <span className="text-xs text-fg">Checked <time dateTime={queue.data.observed_at}>{new Date(queue.data.observed_at).toLocaleTimeString()}</time></span>}
          <Button className="min-h-11" onClick={refresh} disabled={queue.loading}>Refresh</Button>
        </div>
      </header>
      <p role="status" aria-live="polite" className="sr-only">{latest ? ANNOUNCE[latest.phase] : ''}</p>
      {queue.error && <ErrorNote error={`${queue.data ? 'The list could not be refreshed, so it may be out of date.' : 'Repairs could not be loaded, so some may be waiting for a decision that are not shown here.'} (${queue.error})`} onRetry={queue.reload} />}
      {!queue.data && !queue.error && <Skeleton lines={6} />}
      {queue.data && queue.data.total === 0 && <Empty title="No failures reported">Failures reported for this project appear here with their evidence. Nothing is collected from CI until someone starts the CI reader for this project from the command line.</Empty>}
      {queue.data && queue.data.total > 0 && (
        <div className="grid min-w-0 rounded-lg border border-line bg-surface md:grid-cols-[minmax(15rem,3fr)_minmax(0,7fr)]">
          <div className={`min-w-0 md:border-r md:border-line ${selected ? 'max-md:hidden' : ''}`}>
            <div className="md:sticky md:top-16 md:flex md:max-h-[calc(100dvh-4rem)] md:flex-col"><Queue queue={queue.data} selected={selected} onSelect={select} /></div>
          </div>
          <div className={`min-w-0 ${selected ? '' : 'max-md:hidden'}`}>
            {selected ? <Detail key={selected} projectId={projectId} jobId={selected} submissions={submissions} actions={actions} onBack={back} />
              : <div className="p-6"><Empty title="Choose a repair">Its evidence, proposed change and decision open here.</Empty></div>}
          </div>
        </div>
      )}
    </div>
  );
}

export function RepairCenter() {
  const projectId = useAgencyStore((s) => s.projectId);
  if (!projectId) return <Empty title="No project selected">Create or pick a project to see its repairs.</Empty>;
  return <Workbench key={projectId} projectId={projectId} />;
}
