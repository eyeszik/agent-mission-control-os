"use client";

import { useCallback, useEffect, useId, useState, type FormEvent } from 'react';
import type { ImprovementCandidate, MemoryRecord, MetricReading, WithdrawnFigure } from '@amc/shared';
import { listMemory, listWithdrawnFigures, saveFigure, withdrawFigure } from '../../lib/api/agencyOs';
import { ServiceError } from '../../lib/api/client';
import {
  deriveImprovements, getMeasurements, listImprovements, recordMeasurement, reviewImprovement, type MeasurementInput,
} from '../../lib/api/projects';
import { draftToSave, formatValue, savedFigures, withdrawalOf, withWarning, type FigureDraft } from '../../lib/results/savedFigures';
import { useProjectStore } from '../../lib/stores/projectStore';
import { SaveFigureButton, type SaveFigure } from './SaveFigureButton';
import { SavedFigures } from './SavedFigures';
import type { WithdrawFigure } from './WithdrawFigureForm';

const BUTTON = 'px-1.5 py-0.5 rounded-sm border border-zinc-700 text-zinc-300 hover:text-zinc-100 disabled:opacity-40';
const FIELD = 'w-full bg-zinc-900 border border-zinc-700 rounded-sm px-1 text-zinc-200';

const KINDS: Record<ImprovementCandidate['kind'], string> = {
  OPTIMIZATION: 'Improve existing work',
  RESEARCH_REFRESH: 'Refresh research',
  CAMPAIGN_REVISION: 'Revise the campaign',
  STRATEGY_REVISION: 'Revise the strategy',
  DESIGN_SYSTEM_REVISION: 'Revise the design system',
  CAPABILITY_IMPROVEMENT: 'Improve how we work',
};

/** A missing result is said in words and never as a zero; test data is never shown as a result. */
export function describeReading(reading: MetricReading): string {
  if (reading.status === 'NOT_MEASURED' || reading.value == null) return `Not measured: ${reading.reason ?? 'no value'}`;
  const value = formatValue(reading.value, reading.unit);
  if (reading.status === 'SYNTHETIC') return `${value} (test data, not a real result)`;
  if (reading.status === 'MIXED') return `${value} (partly test data, not a real result)`;
  return value;
}

/** Offers to save a reading, for those that can be saved and are not saved yet. */
interface Saving { draftFor: (reading: MetricReading) => FigureDraft | null; onSave: SaveFigure }

function ReadingRow({ reading, saving }: { reading: MetricReading; saving?: Saving }) {
  const missing = reading.status === 'NOT_MEASURED';
  const draft = saving?.draftFor(reading);
  return (
    <li className="py-1 border-b border-zinc-800/60">
      <div className="flex flex-wrap justify-between gap-2">
        <span className="text-zinc-300">{reading.label}</span>
        <span className={missing ? 'text-zinc-500' : 'text-zinc-100'}>{describeReading(reading)}</span>
      </div>
      {!missing && (
        <p className="text-zinc-500 break-words">
          {reading.definition}. {reading.window?.replace('/', ' to ')}, {reading.scope}. Source: {reading.sources.join(', ')}. {reading.attribution_limits}
        </p>
      )}
      {saving && draft && <SaveFigureButton figure={draft} replaces={false} onSave={saving.onSave} />}
    </li>
  );
}

function ReadingGroup({ title, readings, saving }: { title: string; readings: MetricReading[]; saving?: Saving }) {
  return (
    <div>
      <h3 className="text-zinc-400">{title}</h3>
      <ul>{readings.map((reading) => <ReadingRow key={`${reading.metric_id}|${reading.window}|${reading.scope}`} reading={reading} saving={saving} />)}</ul>
    </div>
  );
}

export function ReadingList({ readings, saving }: { readings: MetricReading[]; saving?: Saving }) {
  return (
    <div className="flex flex-col gap-2 text-xs overflow-auto max-h-64" tabIndex={0} role="group" aria-label="Measurements">
      <ReadingGroup title="Marketing results" readings={readings.filter((reading) => reading.kind === 'MARKETING')} saving={saving} />
      <ReadingGroup title="Our own work" readings={readings.filter((reading) => reading.kind === 'OPERATIONAL')} />
    </div>
  );
}

type Review = (item: ImprovementCandidate, decision: 'ACCEPT' | 'DISMISS', reason: string) => Promise<void>;

function ReviewForm({ item, onReview }: { item: ImprovementCandidate; onReview: Review }) {
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const id = useId();
  const decide = async (decision: 'ACCEPT' | 'DISMISS') => {
    setBusy(true);
    try {
      await onReview(item, decision, reason.trim());
    } finally {
      setBusy(false);
    }
  };
  const blocked = busy || reason.trim().length < 3;
  return (
    <div role="group" aria-label={`Review: ${item.statement}`} className="flex flex-col gap-1">
      <label htmlFor={id} className="text-zinc-400">Reason (required)</label>
      <input id={id} value={reason} maxLength={500} disabled={busy} onChange={(event) => setReason(event.target.value)} className={FIELD} />
      <div className="flex flex-wrap gap-1">
        <button type="button" disabled={blocked} onClick={() => void decide('ACCEPT')} className={BUTTON}>Accept</button>
        <button type="button" disabled={blocked} onClick={() => void decide('DISMISS')} className={BUTTON}>Dismiss</button>
      </div>
    </div>
  );
}

function ImprovementRow({ item, onReview }: { item: ImprovementCandidate; onReview: Review }) {
  return (
    <li className="py-2 border-b border-zinc-800/60 flex flex-col gap-1">
      <p className="text-zinc-400">{KINDS[item.kind]}</p>
      <p className="text-zinc-100 break-words">{item.statement}</p>
      <p className="text-zinc-500 break-words">{item.limits}</p>
      <p className="text-zinc-500 break-all">Based on {item.evidence_refs.join(', ')}</p>
      <p className="text-zinc-400">{item.next_step}</p>
      {item.status === 'PROPOSED'
        ? <ReviewForm key={item.content_hash} item={item} onReview={onReview} />
        : <p className="text-zinc-300">{item.status === 'ACCEPTED' ? 'Accepted' : 'Dismissed'} by {item.reviewed_by}: {item.review_reason}</p>}
    </li>
  );
}

export function ImprovementList({ items, onReview }: { items: ImprovementCandidate[]; onReview: Review }) {
  if (items.length === 0) return <p className="text-xs text-zinc-500">No improvements proposed.</p>;
  return <ul className="text-xs">{items.map((item) => <ImprovementRow key={item.candidate_id} item={item} onReview={onReview} />)}</ul>;
}

const TEXT_FIELDS: { name: keyof MeasurementInput; label: string; type: string }[] = [
  { name: 'value', label: 'Value', type: 'number' },
  { name: 'unit', label: 'Unit', type: 'text' },
  { name: 'window_start', label: 'First day', type: 'date' },
  { name: 'window_end', label: 'Last day', type: 'date' },
  { name: 'scope', label: 'What it covers', type: 'text' },
  { name: 'source_ref', label: 'Source (report or export)', type: 'text' },
  { name: 'attribution_limits', label: 'What it cannot show', type: 'text' },
];

function RecordForm({ inputs, onRecord }: { inputs: string[]; onRecord: (input: MeasurementInput) => Promise<boolean> }) {
  const [busy, setBusy] = useState(false);
  const id = useId();
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = event.currentTarget;
    const text = (name: string) => String(new FormData(form).get(name) ?? '').trim();
    setBusy(true);
    const saved = await onRecord({
      metric_input: text('metric_input'), value: Number(text('value')), unit: text('unit'), window_start: text('window_start'),
      window_end: text('window_end'), scope: text('scope'), source_ref: text('source_ref'), attribution_limits: text('attribution_limits'),
    });
    setBusy(false);
    if (saved) form.reset();
  };
  return (
    <details className="text-xs">
      <summary className="text-zinc-300 cursor-pointer">Record a result</summary>
      <form onSubmit={(event) => void submit(event)} className="grid grid-cols-2 gap-2 pt-2">
        <div>
          <label htmlFor={`${id}-metric`} className="text-zinc-400">Measured</label>
          <select id={`${id}-metric`} name="metric_input" required className={FIELD}>
            {inputs.map((name) => <option key={name} value={name}>{name.replaceAll('_', ' ')}</option>)}
          </select>
        </div>
        {TEXT_FIELDS.map((field) => (
          <div key={field.name}>
            <label htmlFor={`${id}-${field.name}`} className="text-zinc-400">{field.label}</label>
            <input id={`${id}-${field.name}`} name={field.name} type={field.type} step="any" required className={FIELD} />
          </div>
        ))}
        <button type="submit" disabled={busy} className={BUTTON}>{busy ? 'Saving…' : 'Record'}</button>
      </form>
    </details>
  );
}

/** Anything but a stored figure is a failure, so it is never reported as saved. */
export function savedNote(status: string, replaces: boolean): string {
  if (status === 'DUPLICATE') return 'That figure is already saved.';
  if (status !== 'ACTIVE') throw new Error('Not in use: the project already holds a higher decision about this figure.');
  return replaces ? 'Replaced. The new figure is verified.' : 'Saved as a verified figure.';
}

/** Whether the number was withdrawn in a way the person saving it has not been shown. */
export function isNewsTo(figure: FigureDraft, withdrawals: readonly WithdrawnFigure[]): boolean {
  const newest = withdrawalOf(figure, withdrawals);
  return newest !== null && newest.memory_id !== figure.withdrawn?.memory_id;
}

export function ResultsPanel() {
  const projectId = useProjectStore((state) => state.activeProjectId);
  const [readings, setReadings] = useState<MetricReading[]>([]);
  const [inputs, setInputs] = useState<string[]>([]);
  const [items, setItems] = useState<ImprovementCandidate[]>([]);
  // Null until it is read, so an unread project never says that nothing was saved.
  const [saved, setSaved] = useState<MemoryRecord[] | null>(null);
  const [withdrawals, setWithdrawals] = useState<WithdrawnFigure[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState('');

  const load = useCallback(async (project: string, current: () => boolean) => {
    const [measured, improvements, memory, withdrawn] = await Promise.all([
      getMeasurements(project), listImprovements(project), listMemory(project, 'M5_PERFORMANCE'),
      listWithdrawnFigures(project),
    ]);
    if (!current()) return;
    setReadings(measured.readings);
    setInputs(measured.metric_inputs);
    setItems(improvements.candidates);
    setSaved(memory);
    setWithdrawals(withdrawn);
  }, []);

  useEffect(() => {
    let active = true;
    setReadings([]);
    setItems([]);
    setSaved(null);
    setError(null);
    setNote('');
    if (projectId) {
      load(projectId, () => active).catch((err: unknown) => {
        if (active) setError(err instanceof Error ? err.message : 'Could not load results');
      });
    }
    return () => { active = false; };
  }, [projectId, load]);

  if (!projectId) return null;
  const current = () => useProjectStore.getState().activeProjectId === projectId;
  const run = async (action: () => Promise<string>): Promise<boolean> => {
    try {
      const done = await action();
      await load(projectId, current);
      if (current()) { setNote(done); setError(null); }
      return true;
    } catch (err) {
      if (current()) setError(err instanceof Error ? err.message : 'That did not work');
      return false;
    }
  };
  const onRecord = (input: MeasurementInput) => run(async () =>
    (await recordMeasurement(projectId, input)).attested ? 'Recorded.' : 'Recorded. It counts once an approver records it too.');
  const onDerive = () => run(async () => {
    const found = (await deriveImprovements(projectId)).candidates.length;
    return found === 0 ? 'Nothing measured calls for a change.' : `${found} improvement${found === 1 ? '' : 's'} found.`;
  });
  const onReview: Review = async (item, decision, reason) => {
    await run(async () => {
      await reviewImprovement(projectId, item, decision, reason);
      return decision === 'ACCEPT' ? 'Accepted. Nothing was changed yet.' : 'Dismissed.';
    });
  };
  const onSave: SaveFigure = async (figure, replaces) => {
    await run(async () => {
      // Someone may have withdrawn this number while the page was open, so nobody saves it without having seen that.
      if (isNewsTo(figure, await listWithdrawnFigures(projectId))) {
        await load(projectId, current);
        throw new Error('Nothing was saved: someone just withdrew that number. The list now shows who and why.');
      }
      const status = await saveFigure(projectId, figure).catch(async (err: unknown) => {
        if (!(err instanceof ServiceError) || err.status !== 422) throw err;
        await load(projectId, current);
        throw new Error('Nothing was saved: the confirmed measurements no longer show that figure. The list now shows the current ones.');
      });
      return savedNote(status, replaces);
    });
  };
  const onWithdraw: WithdrawFigure = async (figure, reason) => {
    await run(async () => {
      await withdrawFigure(projectId, figure.id, reason).catch(async (err: unknown) => {
        if (!(err instanceof ServiceError) || err.status !== 409) throw err;
        await load(projectId, current);
        throw new Error('Nothing was withdrawn: someone already withdrew or replaced that figure. The list now shows the current ones.');
      });
      return 'Withdrawn. Nothing uses that figure any more, and the project history keeps the reason.';
    });
  };
  const saving = saved ? { draftFor: (reading: MetricReading) => withWarning(draftToSave(reading, saved, readings), withdrawals), onSave } : undefined;
  const figures = savedFigures(saved ?? [], readings).map((figure) => ({ ...figure, replacement: withWarning(figure.replacement, withdrawals) }));
  return (
    <section aria-labelledby="results-heading" className="bg-zinc-900/40 border border-zinc-800/60 rounded-xl p-3 flex flex-col gap-3 min-h-0">
      <div className="flex flex-wrap justify-between items-center gap-2 text-xs">
        <h2 id="results-heading" className="font-mono text-zinc-500 uppercase tracking-wider">Results &amp; Improvements</h2>
        <button type="button" onClick={() => void onDerive()} className={BUTTON}>Look for improvements</button>
      </div>
      {error && <p role="alert" className="text-xs text-rose-300">{error}</p>}
      <p role="status" className="text-xs text-zinc-400">{note}</p>
      {saved && <SavedFigures figures={figures} onSave={onSave} onWithdraw={onWithdraw} />}
      <ReadingList readings={readings} saving={saving} />
      <RecordForm inputs={inputs} onRecord={onRecord} />
      <ImprovementList items={items} onReview={onReview} />
    </section>
  );
}
