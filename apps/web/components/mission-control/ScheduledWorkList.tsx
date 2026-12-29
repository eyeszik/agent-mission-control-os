"use client";

import { useState } from 'react';
import type { CalendarEntry } from '../../lib/api/projects';

const EDITABLE: ReadonlyArray<CalendarEntry['status']> = ['PENDING', 'BLOCKED'];

/** Reasons a person can act on, in words. Any other code is shown as it is. */
const REASONS: Record<string, string> = {
  'CLIENT_NOT_ACTIVE:OFFBOARDING': 'the client is being offboarded',
  'CLIENT_NOT_ACTIVE:ARCHIVED': 'the client is archived',
  DUE_BEFORE_CLIENT_RESTORED: 'its time passed before the client was active again, so choose a new time',
};

/** What the scheduler would do with this entry, never worded as published: only the publication state says that. */
export function describeReadiness(entry: CalendarEntry): string {
  if (entry.readiness === 'CLOSED') return entry.status;
  if (entry.readiness === 'BLOCKED') return `Blocked: ${entry.readiness_reasons.map((code) => REASONS[code] ?? code).join(', ')}`;
  return entry.publication_mode === 'LIVE' ? 'Ready' : 'Ready (dry run, nothing is published)';
}

const WARNINGS: Record<string, (rest: string[]) => string> = {
  CHANNEL_RULES_UNKNOWN: ([channel]) => `limits for ${channel} are not known, so the text was not checked`,
  CHANNEL_TEXT_NOT_CHECKED: ([, field]) => `the draft has no ${field}, so its length was not checked`,
  CHANNEL_GUIDELINE: ([, field, size]) => `the ${field} is longer than advised (${size.split('>').join(' of ')})`,
};

/** Shown beside readiness, never instead of it: a warning does not stop the work. */
export function describeWarning(code: string): string {
  const [kind, ...rest] = code.split(':');
  return `Check: ${WARNINGS[kind]?.(rest) ?? code}`;
}

type RowActions = {
  onReschedule: (entry: CalendarEntry, scheduledFor: string) => void;
  onCancel: (entry: CalendarEntry) => void;
};

function EntryControls({ entry, onReschedule, onCancel }: RowActions & { entry: CalendarEntry }) {
  const [when, setWhen] = useState('');
  const name = entry.title ?? entry.job_kind;
  const button = 'px-1.5 py-0.5 rounded-sm border border-zinc-700 text-zinc-300 hover:text-zinc-100 disabled:opacity-40';
  return (
    <div className="flex flex-wrap gap-1">
      <input type="datetime-local" value={when} onChange={(event) => setWhen(event.target.value)} aria-label={`New time for ${name} (your local time)`}
        className="bg-zinc-900 border border-zinc-700 rounded-sm px-1 text-zinc-200" />
      <button type="button" disabled={!when} aria-label={`Move ${name}`} onClick={() => onReschedule(entry, new Date(when).toISOString())} className={button}>Move</button>
      <button type="button" aria-label={`Cancel ${name}`} onClick={() => onCancel(entry)} className={button}>Cancel</button>
    </div>
  );
}

function EntryRow({ entry, ...actions }: RowActions & { entry: CalendarEntry }) {
  return (
    <li className="text-xs border-b border-zinc-800/40 py-1.5 last:border-0 flex flex-col gap-1">
      <div className="flex justify-between gap-2">
        <span className="text-zinc-200 truncate">{entry.title ?? entry.job_kind}</span>
        <span className="font-mono text-zinc-400 shrink-0">{entry.channel ?? entry.job_kind}</span>
      </div>
      <time dateTime={entry.due_at} className="font-mono text-zinc-400">{entry.local_time.slice(0, 16).replace('T', ' ')} {entry.timezone}</time>
      <p className={entry.readiness === 'BLOCKED' ? 'text-amber-300 break-words' : 'text-zinc-400'}>{describeReadiness(entry)}</p>
      {entry.warnings.map((code) => <p key={code} className="text-amber-300 break-words">{describeWarning(code)}</p>)}
      {EDITABLE.includes(entry.status) && <EntryControls entry={entry} {...actions} />}
    </li>
  );
}

export function ScheduledWorkList({ entries, truncated, ...actions }: RowActions & { entries: CalendarEntry[]; truncated: boolean }) {
  return (
    <div>
      <h3 className="text-xs text-zinc-500">Scheduled work</h3>
      {entries.length === 0 && <p className="text-xs text-zinc-400">Nothing is scheduled.</p>}
      <ul className="overflow-auto max-h-64">{entries.map((entry) => <EntryRow key={entry.job_id} entry={entry} {...actions} />)}</ul>
      {truncated && <p className="text-xs text-zinc-400">Showing the first {entries.length}; more work is scheduled later.</p>}
    </div>
  );
}
