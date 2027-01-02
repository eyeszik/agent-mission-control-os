"use client";

import type { ReactNode } from 'react';
import type { RepairText } from '@amc/shared';
import type { EvidenceEntry } from '../../lib/repairs/evidence';
import { KIND_WORDS } from '../../lib/repairs/evidence';
import type { PatchFile, PatchLine } from '../../lib/repairs/patch';
import { plural, when } from '../../lib/repairs/words';
import { Badge, focusRing } from '../agency/ui';

export function Section({ id, title, note, children }: { id: string; title: string; note?: ReactNode; children: ReactNode }) {
  return (
    <section aria-labelledby={id} className="flex min-w-0 flex-col gap-3 border-t border-line px-4 py-6 sm:px-6">
      <div>
        <h3 id={id} tabIndex={-1} className={`scroll-mt-20 text-base font-semibold text-fg-strong ${focusRing}`}>{title}</h3>
        {note && <p className="mt-1 max-w-prose text-sm text-fg">{note}</p>}
      </div>
      {children}
    </section>
  );
}

/** Untrusted text, always as text. Says when it is not the whole original. */
export function Excerpt({ value, label }: { value: RepairText; label: string }) {
  return (
    <div className="flex min-w-0 flex-col gap-1">
      <pre role="region" aria-label={label} tabIndex={0}
        className={`max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-md border border-line bg-canvas p-3 font-mono text-xs leading-relaxed text-fg-strong ${focusRing}`}>{value.text}</pre>
      {value.hidden && <p className="text-xs text-status-warning">Some text is hidden because it looks like a secret or personal data.</p>}
      {value.cut && <p className="text-xs text-status-warning">Only the first part is shown.</p>}
    </div>
  );
}

function SpineEntry({ entry }: { entry: EvidenceEntry }) {
  const verified = entry.kind === 'VERIFIED';
  return (
    <li className="relative flex min-w-0 flex-col gap-2 pb-6 pl-6 last:pb-0">
      <span aria-hidden="true" className={`absolute -left-1 top-1.5 h-2 w-2 rounded-sm border border-fg-strong ${verified ? 'bg-fg-strong' : 'bg-surface'}`} />
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="text-xs text-fg" title={KIND_WORDS[entry.kind].meaning}>{KIND_WORDS[entry.kind].label}</span>
        <h4 className="text-sm font-semibold text-fg-strong">{entry.title}</h4>
        <Badge tone={entry.state.tone} label={entry.state.label} />
      </div>
      <p className="break-words text-xs text-fg">{entry.source}{entry.at && <> · <time dateTime={entry.at}>{when(entry.at)}</time></>}</p>
      {entry.excerpt && <Excerpt value={entry.excerpt} label={`${entry.title}: recorded text`} />}
      {entry.facts.length > 0 && (
        <dl className="flex flex-col gap-1 text-xs">
          {entry.facts.map(([name, value]) => (
            <div key={name} className="flex flex-wrap gap-x-2"><dt className="text-fg">{name}</dt><dd className="min-w-0 break-all font-mono text-fg-strong">{value}</dd></div>
          ))}
        </dl>
      )}
    </li>
  );
}

export function EvidenceSpine({ entries }: { entries: EvidenceEntry[] }) {
  return <ol aria-label="Evidence, oldest first" className="ml-1 flex flex-col border-l border-line-strong">{entries.map((entry) => <SpineEntry key={entry.id} entry={entry} />)}</ol>;
}

const LINE_CLASS: Record<PatchLine['kind'], string> = {
  add: 'border-status-success text-status-success', remove: 'border-status-danger text-status-danger',
  same: 'border-transparent text-fg', hunk: 'border-transparent text-status-info', note: 'border-transparent text-fg',
};

/** The + and - stay in the text, so the change does not depend on colour. */
export function Patch({ files }: { files: PatchFile[] }) {
  return (
    <div className="flex min-w-0 flex-col gap-4">
      {files.map((file, i) => (
        <figure key={`${file.path}-${i}`} className="min-w-0 rounded-md border border-line">
          <figcaption className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-3 py-2 text-xs">
            <span className="min-w-0 break-all font-mono text-fg-strong">{file.path}</span>
            <span className="text-fg">{plural(file.added, 'line')} added, {plural(file.removed, 'line')} removed</span>
          </figcaption>
          <pre role="region" aria-label={`Proposed change to ${file.path}`} tabIndex={0} className={`max-h-[32rem] overflow-auto bg-canvas py-2 font-mono text-xs leading-relaxed ${focusRing}`}>
            {file.lines.map((line, n) => (
              <span key={n} className={`flex min-w-max border-l-2 pr-3 ${LINE_CLASS[line.kind]}`}>
                <span aria-hidden="true" className="w-10 shrink-0 select-none pr-3 text-right text-fg">{line.after ?? line.before ?? ''}</span>
                <span className="whitespace-pre">{line.text || ' '}{'\n'}</span>
              </span>
            ))}
          </pre>
        </figure>
      ))}
    </div>
  );
}
