"use client";

import type { Handoff, LinkedWork, SavedBrief } from '@amc/shared';
import { decideApplicability, listTasks } from '../../../lib/api/agencyFramework';
import { linkBriefWork, newKey } from '../../../lib/api/agencyOs';
import type { BriefForm } from '../../../lib/agency/brief';
import { useAgencyStore } from '../../../lib/stores/agencyStore';
import { Badge, Button, Card, Empty, ErrorNote, Field, RunnerOutput, Skeleton, inputClass, useRunner } from '../ui';

type FrameworkRow = Handoff['framework'][number];

const FIELDS: { key: keyof BriefForm; label: string; hint: string; rows: number; max: number }[] = [
  { key: 'business_name', label: 'Business name', hint: 'As it should appear.', rows: 1, max: 200 },
  { key: 'url', label: 'Current web address', hint: 'Recorded only. It is not visited.', rows: 1, max: 500 },
  { key: 'description', label: 'What the business does', hint: 'In your own words.', rows: 2, max: 2000 },
  { key: 'objectives', label: 'Objectives', hint: 'One per line, up to 10.', rows: 3, max: 5000 },
  { key: 'constraints', label: 'Constraints', hint: 'One per line, up to 10.', rows: 3, max: 5000 },
];

export function BriefDetailsForm({ form, onChange }: { form: BriefForm; onChange: (form: BriefForm) => void }) {
  return (
    <fieldset className="grid gap-3 lg:grid-cols-2">
      <legend className="mb-2 text-sm font-semibold text-fg-strong">Details (optional)</legend>
      {FIELDS.map((f) => (
        <Field key={f.key} label={f.label} hint={f.hint} htmlFor={`brief-${f.key}`}>
          {f.rows === 1
            ? <input id={`brief-${f.key}`} maxLength={f.max} value={form[f.key]} onChange={(e) => onChange({ ...form, [f.key]: e.target.value })} className={inputClass} />
            : <textarea id={`brief-${f.key}`} rows={f.rows} maxLength={f.max} value={form[f.key]} onChange={(e) => onChange({ ...form, [f.key]: e.target.value })} className={inputClass} />}
        </Field>
      ))}
    </fieldset>
  );
}

function Lines({ title, items }: { title: string; items: string[] }) {
  if (items.length === 0) return null;
  return (
    <div>
      <h4 className="text-sm font-semibold text-fg-strong">{title}</h4>
      <ul className="mt-1 list-disc pl-5 text-sm text-fg">{[...new Set(items)].map((i) => <li key={i} className="break-words">{i}</li>)}</ul>
    </div>
  );
}

function OpenOwner({ owner }: { owner: Handoff['owner'] }) {
  const setSection = useAgencyStore((s) => s.setSection);
  const { section, href } = owner;
  if (section) return <Button onClick={() => setSection(section)}>Open {owner.label}</Button>;
  if (href) return <a href={href} className="text-sm font-medium text-accent underline underline-offset-2">Open {owner.label}</a>;
  return null;
}

/** Who produces the work, what must exist first, and what is still open. */
export function HandoffSummary({ handoff }: { handoff: Handoff }) {
  return (
    <div className="flex flex-col gap-3">
      <p className="text-sm text-fg-strong"><strong>{handoff.title}</strong> is produced in {handoff.owner.label}. {handoff.owner.next_step}</p>
      {handoff.prerequisites.map((p) => (
        <p key={p.id} className="flex flex-wrap items-center gap-2 text-sm text-fg">
          <Badge status={p.met ? 'READY' : 'BLOCKED_DEPENDENCY'} />{p.detail}
        </p>
      ))}
      <div>
        <h4 className="text-sm font-semibold text-fg-strong">Research questions</h4>
        <ul className="mt-1 flex flex-col gap-2">
          {handoff.research_questions.map((q) => (
            <li key={q.question_id} className="flex flex-wrap items-center justify-between gap-2 text-sm text-fg">
              <span className="min-w-0 break-words">{q.text}</span><Badge status={q.status} />
            </li>
          ))}
        </ul>
      </div>
      <Lines title="Still open" items={handoff.unresolved} />
      <Lines title="Already in this project" items={handoff.sources.map((s) => s.label)} />
      <Lines title="Earlier work of this kind" items={handoff.existing_work.map((w) => `${w.label} v${w.version}`)} />
    </div>
  );
}

const verdict = (row: FrameworkRow): string => (row.proposal === 'REQUIRED' ? 'required' : 'conditional');

/** Proposed applicability. A person confirms each module; tasks that already have a decision are left alone. */
export function FrameworkProposal({ planId, rows, onDecided }: { planId: string | null; rows: FrameworkRow[]; onDecided: () => void }) {
  const runner = useRunner();
  const setSection = useAgencyStore((s) => s.setSection);
  const confirm = (plan: string, row: FrameworkRow) => runner.run(`Record ${row.module_id}`, async () => {
    const open = await listTasks(plan, { module_id: row.module_id, applicability: 'UNASSESSED' });
    if (open.length === 0) { onDecided(); return `${row.module_id}: every task was already decided`; }
    const out = await decideApplicability(plan, open.map((t) => ({ task_id: t.task_id, applicability: row.proposal, reason: row.reason })));
    onDecided();
    return `${row.module_id}: ${out.applied.length} task(s) marked ${verdict(row)}${out.skipped.length ? `, ${out.skipped.length} skipped` : ''}`;
  });
  return (
    <div>
      <h4 className="text-sm font-semibold text-fg-strong">Agency work this brief may need</h4>
      <p className="text-xs text-fg">Proposed from the kind of work. Nothing is decided until you confirm it; modules not listed stay undecided.</p>
      {!planId && (
        <p className="mt-2 flex flex-wrap items-center gap-2 text-sm text-fg">
          Choose the engagement type and scope first; they can&apos;t be changed later.
          <Button onClick={() => setSection('framework')}>Start the Operating Framework</Button>
        </p>
      )}
      <ul className="mt-2 flex flex-col divide-y divide-line">
        {rows.map((row) => (
          <li key={row.module_id} className="flex flex-col gap-2 py-2 text-sm sm:flex-row sm:items-center sm:justify-between">
            <span className="min-w-0 text-fg"><span className="font-medium text-fg-strong">{row.title}</span> · {row.reason}</span>
            {planId && row.undecided > 0 && (
              <Button disabled={runner.busy} onClick={() => confirm(planId, row)}>Mark {row.undecided} tasks {verdict(row)}<span className="sr-only"> for {row.title}</span></Button>
            )}
            {planId && row.undecided === 0 && <span className="text-xs text-fg">Every task is decided</span>}
            {!planId && <span className="text-xs text-fg">{row.tasks} tasks, proposed {verdict(row)}</span>}
          </li>
        ))}
      </ul>
      <RunnerOutput message={runner.message} error={runner.error} />
    </div>
  );
}

const LINK_NOTE: Record<LinkedWork['state'], string> = {
  CURRENT: '', NEWER_VERSION: 'A newer version exists. Check it still answers this brief.',
  BRIEF_CHANGED: 'The brief changed after this was linked. Check it still fits.',
  OUT_OF_DATE: 'Something it was made from has changed. Make a new version, then link that.', MISSING: 'This file is no longer in the project.',
};
const APPROVAL_NOTE: Record<LinkedWork['approval'], string> = {
  none: 'not approved', pending: 'waiting for an approver', approved: 'approved', rejected: 'rejected by a reviewer',
};

const standing = (w: LinkedWork): string => (w.deliverable ? 'approved and ready to deliver' : APPROVAL_NOTE[w.approval]);

function LinkedRow({ work, busy, onSet }: { work: LinkedWork; busy: boolean; onSet: (version: number, linked: boolean) => void }) {
  const again = work.state === 'NEWER_VERSION' || work.state === 'BRIEF_CHANGED' ? work.current_version : null;
  return (
    <li className="flex flex-wrap items-center justify-between gap-2 text-sm text-fg">
      <span className="min-w-0 break-words">
        <span className="font-medium text-fg-strong">{work.label}</span> version {work.version}
        {work.current_version !== null && <> · {work.state === 'NEWER_VERSION' ? `version ${work.current_version} is ` : ''}{standing(work)}</>}
        {work.handed_over_to && <> · handed over to {work.handed_over_to}</>}
        {LINK_NOTE[work.state] && <span className="block text-status-warning">{LINK_NOTE[work.state]}</span>}
      </span>
      <span className="flex flex-wrap gap-2">
        {again !== null && <Button disabled={busy} onClick={() => onSet(again, true)}>Link version {again}<span className="sr-only"> of {work.label}</span></Button>}
        <Button variant="ghost" disabled={busy} onClick={() => onSet(work.version, false)}>Unlink<span className="sr-only"> {work.label}</span></Button>
      </span>
    </li>
  );
}

/** Which stored files answer this brief. A person says so; nothing is matched for them, and linking approves nothing. */
export function BriefWork({ projectId, saved, onChanged }: { projectId: string; saved: SavedBrief; onChanged: () => void }) {
  const runner = useRunner();
  const linked = new Set(saved.work.map((w) => w.artifact_id));
  const others = (saved.handoff?.existing_work ?? []).filter((w) => !linked.has(w.artifact_id));
  const set = (artifactId: string, label: string, version: number, link: boolean) => runner.run(link ? 'Link work' : 'Unlink work', async () => {
    await linkBriefWork(projectId, saved.artifact_id, { artifact_id: artifactId, version, brief_version: saved.version, linked: link }, newKey());
    onChanged();
    return link ? `Linked ${label} version ${version}` : `Unlinked ${label}`;
  });
  return (
    <div className="flex flex-col gap-2">
      <h4 className="text-sm font-semibold text-fg-strong">Finished work for this brief</h4>
      {saved.work.length === 0 && <p className="text-sm text-fg">Nothing is linked yet.{others.length === 0 && ' Work of this kind appears here once it is stored in the project.'}</p>}
      <ul className="flex flex-col gap-2">
        {saved.work.map((w) => <LinkedRow key={w.artifact_id} work={w} busy={runner.busy} onSet={(version, link) => set(w.artifact_id, w.label, version, link)} />)}
      </ul>
      {others.length > 0 && <p className="text-xs text-fg">Also in this project. Link a file only if it answers this brief; linking does not approve it.</p>}
      <ul className="flex flex-col gap-2">
        {others.map((w) => (
          <li key={w.artifact_id} className="flex flex-wrap items-center justify-between gap-2 text-sm text-fg">
            <span className="min-w-0 break-words">{w.label} version {w.version}</span>
            <Button disabled={runner.busy} onClick={() => set(w.artifact_id, w.label, w.version, true)}>Link to this brief<span className="sr-only"> ({w.label})</span></Button>
          </li>
        ))}
      </ul>
      <RunnerOutput message={runner.message} error={runner.error} />
    </div>
  );
}

function SavedBriefRow({ projectId, saved, onEdit, onDecided }: { projectId: string; saved: SavedBrief; onEdit: (saved: SavedBrief) => void; onDecided: () => void }) {
  if (!saved.handoff) {
    return <li className="flex flex-wrap items-center gap-2 py-3 text-sm text-fg"><Badge status={saved.status} />Save the brief again to replace it.</li>;
  }
  return (
    <li className="flex flex-col gap-4 py-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="min-w-0 break-words text-sm font-medium text-fg-strong">{saved.request}</p>
        <span className="text-xs text-fg">Version {saved.version}</span>
      </div>
      <HandoffSummary handoff={{ ...saved.handoff, existing_work: [] }} />
      <BriefWork projectId={projectId} saved={saved} onChanged={onDecided} />
      <div className="flex flex-wrap items-center gap-3">
        <OpenOwner owner={saved.handoff.owner} />
        <Button variant="ghost" onClick={() => onEdit(saved)}>Edit details</Button>
      </div>
      <FrameworkProposal planId={saved.framework_plan_id} rows={saved.handoff.framework} onDecided={onDecided} />
    </li>
  );
}

export function SavedBriefs({ projectId, briefs, error, onReload, onEdit }: {
  projectId: string; briefs: SavedBrief[] | null; error: string | null; onReload: () => void; onEdit: (saved: SavedBrief) => void;
}) {
  return (
    <Card id="saved-briefs" title="Saved briefs" description="Websites, campaigns, brand strategy, automations and research. Each shows where the project stands now.">
      {error && <ErrorNote error={error} onRetry={onReload} />}
      {!briefs && !error && <Skeleton />}
      {briefs && briefs.length === 0 && <Empty title="No saved briefs yet">Preview a brief for a website, campaign, brand strategy, automation or research, then save it.</Empty>}
      <ul className="flex flex-col divide-y divide-line">
        {(briefs ?? []).map((b) => <SavedBriefRow key={b.artifact_id} projectId={projectId} saved={b} onEdit={onEdit} onDecided={onReload} />)}
      </ul>
    </Card>
  );
}
