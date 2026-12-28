"use client";

import { useState } from 'react';
import type { Deliverable, Handover } from '@amc/shared';
import { newKey, recordHandover, takeBackHandover } from '../../../lib/api/agencyOs';
import { Button, Field, inputClass, useRunner, RunnerOutput } from '../ui';

const day = (at: string): string => new Date(at).toLocaleDateString(undefined, { dateStyle: 'medium' });

/** What the receiver holds, and whether it is still the current version. */
export function HandoverSummary({ deliverable }: { deliverable: Deliverable }) {
  const [last] = deliverable.handover.records;
  if (!last) {
    const rightsOnly = deliverable.release.allowed && deliverable.handover.blocked_by.length > 0;
    return <span className="text-xs text-fg">{rightsOnly ? 'Not yet. Record its usage rights in the project workspace first' : 'Not yet'}</span>;
  }
  return (
    <span className="text-xs text-fg">
      <span className="font-medium text-fg-strong">Version {last.version}</span> to {last.recipient}
      {last.version !== deliverable.version && <span className="block text-status-warning">Version {deliverable.version} has not been handed over</span>}
    </span>
  );
}

function HandoverRow({ row, busy, onTakeBack }: { row: Handover; busy: boolean; onTakeBack: () => void }) {
  return (
    <li className="flex flex-wrap items-center justify-between gap-2 text-sm text-fg">
      <span className="min-w-0 break-words">
        <span className="font-medium text-fg-strong">Version {row.version}</span> to {row.recipient} · recorded {day(row.recorded_at)} by {row.recorded_by}
        {row.note && <span className="block">{row.note}</span>}
      </span>
      <Button variant="ghost" disabled={busy} onClick={onTakeBack}>Recorded by mistake<span className="sr-only"> (version {row.version} to {row.recipient})</span></Button>
    </li>
  );
}

function RecordForm({ deliverable, busy, onRecord }: { deliverable: Deliverable; busy: boolean; onRecord: (recipient: string, note: string) => void }) {
  const [recipient, setRecipient] = useState('');
  const [note, setNote] = useState('');
  return (
    <form className="flex flex-col gap-3" onSubmit={(e) => { e.preventDefault(); onRecord(recipient, note); }}>
      <Field label="Who received it?" htmlFor="handover-recipient" hint="A company or a role is enough. Leave out private contact details.">
        <input id="handover-recipient" required maxLength={200} value={recipient} onChange={(e) => setRecipient(e.target.value)} className={inputClass} />
      </Field>
      <Field label="Note (optional)" htmlFor="handover-note" hint="For example how it was handed over.">
        <textarea id="handover-note" rows={2} maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} className={inputClass} />
      </Field>
      <div><Button type="submit" variant="primary" disabled={busy || !recipient.trim()}>Record that version {deliverable.version} was handed over</Button></div>
    </form>
  );
}

/** Records what a person already handed over. It sends nothing. */
export function HandoverPanel({ projectId, deliverable, onChanged, onClose }: {
  projectId: string; deliverable: Deliverable; onChanged: () => void; onClose: () => void;
}) {
  const runner = useRunner();
  const { ready, records } = deliverable.handover;
  const record = (recipient: string, note: string) => runner.run('Record handover', async () => {
    const saved = await recordHandover(projectId, deliverable.artifact_id, { version: deliverable.version, recipient, note }, newKey());
    onChanged();
    return `Recorded: version ${saved.version} to ${saved.recipient}. Nothing was sent.`;
  });
  const takeBack = (row: Handover) => runner.run('Take back the record', async () => {
    await takeBackHandover(projectId, row.handover_id);
    onChanged();
    return `Taken back: version ${row.version} to ${row.recipient}. Both steps stay in the history.`;
  });
  return (
    <section aria-labelledby="handover-title" className="flex flex-col gap-3 rounded-md border border-line p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id="handover-title" className="min-w-0 break-words text-sm font-semibold text-fg-strong">Handover of {deliverable.artifact_key}</h3>
        <Button variant="ghost" onClick={onClose}>Close</Button>
      </div>
      <p className="text-xs text-fg">This records what you handed over yourself. It sends nothing.</p>
      <ul className="flex flex-col gap-2">{records.map((r) => <HandoverRow key={r.handover_id} row={r} busy={runner.busy} onTakeBack={() => takeBack(r)} />)}</ul>
      {ready
        ? <RecordForm key={records.length} deliverable={deliverable} busy={runner.busy} onRecord={record} />
        : <p className="text-sm text-fg">Version {deliverable.version} can&apos;t be recorded yet: only an approved, current version with its rights in order can be handed over.</p>}
      <RunnerOutput message={runner.message} error={runner.error} />
    </section>
  );
}
