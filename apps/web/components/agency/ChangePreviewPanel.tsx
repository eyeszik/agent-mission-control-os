"use client";

import { useEffect, useRef, useState, type ReactNode } from 'react';
import type { ChangePreview } from '@amc/shared';
import { summarizePreview, unknownReason, type PreviewState } from '../../lib/agency/changePreview';
import { Badge, Button, Hash, Skeleton } from './ui';

// C02 change preview (WP04). Shows what a revision would affect before it is
// applied. It authorizes nothing: applying sends back only the preview hash,
// and the server recomputes the preview and refuses if it has moved.

type Labels = Readonly<Record<string, string>>;

const COVERAGE: Record<ChangePreview['coverage'], { icon: string; label: string; tone: 'success' | 'warning' | 'danger' }> = {
  COMPLETE: { icon: '✓', label: 'Complete coverage', tone: 'success' },
  PARTIAL: { icon: '!', label: 'Partial coverage', tone: 'warning' },
  UNKNOWN: { icon: '?', label: 'Coverage unknown', tone: 'danger' },
};

export function CoverageBadge({ coverage }: { coverage: ChangePreview['coverage'] }) {
  const c = COVERAGE[coverage];
  // Text plus an icon, never colour alone; the icon is decorative.
  return <Badge tone={c.tone} label={`${c.icon} ${c.label}`} status={coverage} />;
}

function nameOf(labels: Labels, id: string): string {
  return labels[id] ?? id;
}

function RefList({ title, empty, children }: { title: string; empty: string; children: ReactNode[] }) {
  return (
    <div className="flex min-w-0 flex-col gap-1">
      <h4 className="text-sm font-medium text-fg-strong">{title} ({children.length})</h4>
      {children.length ? <ul className="flex flex-col gap-1 text-sm text-fg">{children}</ul> : <p className="text-sm text-fg">{empty}</p>}
    </div>
  );
}

function PartialBanner({ preview, labels, focusRef }: { preview: ChangePreview; labels: Labels; focusRef: React.Ref<HTMLDivElement> }) {
  return (
    <div ref={focusRef} tabIndex={-1} role="alert" className="flex flex-col gap-1 rounded-md border border-status-warning p-3 text-sm text-fg-strong">
      <p className="font-medium">Impact is only partly known. Artifacts not listed below may still be affected.</p>
      <ul className="list-disc pl-5 text-fg">
        {preview.unknown_edges.map((e) => (
          <li key={`${e.from_ref}->${e.to_ref ?? '?'}:${e.reason}`}>
            {nameOf(labels, e.to_ref ?? e.from_ref)}: {unknownReason(e.reason)}
          </li>
        ))}
      </ul>
    </div>
  );
}

function Impact({ preview, labels }: { preview: ChangePreview; labels: Labels }) {
  const s = summarizePreview(preview);
  const item = (id: string, note: string) => <li key={id} className="break-words"><span className="text-fg-strong">{nameOf(labels, id)}</span> — {note}</li>;
  return (
    <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
      <RefList title="Invalidated" empty={s.noDependents ? 'No dependents.' : 'None listed.'}>
        {s.invalidated.map((a) => item(a.artifact_id, a.edit_request_will_open ? 'edit request will open' : 'must be redone'))}
      </RefList>
      <RefList title="Needs review" empty="None listed.">
        {s.review.map((a) => item(a.artifact_id, a.via === 'claim_join' ? 'shares a claim' : 'soft dependency'))}
      </RefList>
      <RefList title="Preserved" empty={preview.coverage === 'COMPLETE' ? 'Nothing else in this project.' : 'Not listed while coverage is partial.'}>
        {s.preserved.map((p) => item(p.artifact_id, `stays at v${p.version}`))}
      </RefList>
    </div>
  );
}

export interface ChangePreviewPanelProps {
  state: PreviewState;
  labels?: Labels;
  applying?: boolean;
  onApply: (preview: ChangePreview) => void;
  onRecompute: () => void;
  onCancel: () => void;
}

function Blocker({ children, focusRef, action }: { children: ReactNode; focusRef: React.Ref<HTMLDivElement>; action?: ReactNode }) {
  return (
    <div ref={focusRef} tabIndex={-1} role="alert" className="flex flex-col gap-2 rounded-md border border-status-danger p-3 text-sm text-status-danger">
      <span>{children}</span>
      {action}
    </div>
  );
}

function ReadyBody({ preview, labels, applying, onApply }: { preview: ChangePreview; labels: Labels; applying: boolean; onApply: (p: ChangePreview) => void }) {
  const s = summarizePreview(preview);
  const [acknowledged, setAcknowledged] = useState(false);
  const focusRef = useRef<HTMLDivElement>(null);
  useEffect(() => { setAcknowledged(false); focusRef.current?.focus(); }, [preview.preview_hash]);
  return (
    <>
      <div className="flex flex-wrap items-center gap-2 text-sm text-fg">
        <CoverageBadge coverage={preview.coverage} />
        <span>Revising <span className="text-fg-strong">{nameOf(labels, preview.subject_ref.ref)}</span> from v{preview.subject_ref.version}.</span>
        <span>{s.editRequests} edit request(s) will open; {s.approvalsToStale} approval(s) will go stale.</span>
      </div>
      {s.needsAcknowledgement && <PartialBanner preview={preview} labels={labels} focusRef={focusRef} />}
      <Impact preview={preview} labels={labels} />
      <div className="flex flex-col gap-2 border-t border-line pt-3">
        <div className="text-xs text-fg">Preview <Hash value={preview.preview_hash} /></div>
        {s.needsAcknowledgement && (
          <label className="flex items-start gap-2 text-sm text-fg-strong">
            <input type="checkbox" checked={acknowledged} onChange={(e) => setAcknowledged(e.target.checked)} />
            I understand some impact is unknown and want to apply this revision anyway.
          </label>
        )}
        <Button variant="primary" className="self-start" disabled={applying || (s.needsAcknowledgement && !acknowledged)} onClick={() => onApply(preview)}>
          {applying ? 'Applying…' : 'Apply revision'}
        </Button>
      </div>
    </>
  );
}

/** The C02 panel for one proposed revision. Single column below 640px. */
export function ChangePreviewPanel({ state, labels = {}, applying = false, onApply, onRecompute, onCancel }: ChangePreviewPanelProps) {
  const focusRef = useRef<HTMLDivElement>(null);
  useEffect(() => { focusRef.current?.focus(); }, [state.kind]);
  if (state.kind === 'idle') return null;
  return (
    <section aria-label="Change impact" aria-busy={state.kind === 'loading'} className="flex min-w-0 flex-col gap-3 rounded-md border border-line p-3">
      <h3 className="text-sm font-semibold text-fg-strong">Change impact</h3>
      {state.kind === 'loading' && <Skeleton lines={4} />}
      {state.kind === 'ready' && <ReadyBody preview={state.preview} labels={labels} applying={applying} onApply={onApply} />}
      {state.kind === 'stale' && (
        <Blocker focusRef={focusRef} action={<Button variant="secondary" className="self-start" onClick={onRecompute}>Recompute impact</Button>}>
          The project changed since this impact was computed, so the revision was not applied. Recompute it and review again. ({state.message})
        </Blocker>
      )}
      {state.kind === 'not_found' && <Blocker focusRef={focusRef}>This deliverable was not found in this project.</Blocker>}
      {state.kind === 'read_only' && <Blocker focusRef={focusRef}>{state.message}. Ask someone who can edit this project to apply it.</Blocker>}
      {state.kind === 'error' && (
        <Blocker focusRef={focusRef} action={<Button variant="secondary" className="self-start" onClick={onRecompute}>Try again</Button>}>{state.message}</Blocker>
      )}
      <div><Button variant="ghost" onClick={onCancel}>Cancel</Button></div>
    </section>
  );
}
