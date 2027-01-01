"use client";

import { useState } from 'react';
import type { AvicNote, AvicNotePlacement, AvicNoteRegion, AvicNotesResponse, AvicProofRef } from '@amc/shared';
import { askAiReviewer, createNote, getNotes, reviewNote, type NoteMark } from '../../lib/api/avic';
import { ServiceError } from '../../lib/api/client';
import { regionLabel } from '../../lib/avic/construction';
import { parseRegion, parseSize, proofKey, proofLabel, reviewOf, toText, verdictText, viewText, type RegionText, type SizeText } from '../../lib/avic/notes';
import { Badge, Button, Card, ErrorNote, Field, RunnerOutput, Skeleton, inputClass, useLoad, useRunner } from '../agency/ui';
import { ProofCrop, ProofImage } from './ProofImage';

// Visual notes: pin what must be true to one exact proof, then check it on a later version. The server finds the marked
// element, decides whether a version is a genuine successor, and records who answered. A verdict closes the note for
// that version only; it does not approve the artwork.

interface Size { width: number; height: number }
interface Selection { text: RegionText; element: string }

const START: AvicNoteRegion = { x: 1000, y: 4500, width: 3000, height: 1500 };
const SIDES: [keyof AvicNoteRegion, string][] = [['x', 'Left'], ['y', 'Top'], ['width', 'Width'], ['height', 'Height']];

function RegionFields({ id, value, elements, onChange }: { id: string; value: Selection; elements: string[]; onChange: (v: Selection) => void }) {
  return (
    <div className="flex flex-col gap-3">
      <Field label="Attached to" htmlFor={`${id}-element`} hint="An attached mark follows its letter into later versions.">
        <select id={`${id}-element`} className={inputClass} value={value.element} onChange={(e) => onChange({ ...value, element: e.target.value })}>
          <option value="">Nothing: mark it again by hand each time</option>
          {elements.map((e) => <option key={e} value={e}>{regionLabel(e)}</option>)}
        </select>
      </Field>
      <fieldset className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <legend className="mb-1 text-sm text-fg">Region, in percent of the artwork. Type it or drag on the proof, and include everything the note mentions.</legend>
        {SIDES.map(([side, label]) => (
          <Field key={side} label={label} htmlFor={`${id}-${side}`}>
            <input id={`${id}-${side}`} type="number" min={0} max={100} step={0.5} className={inputClass} value={value.text[side]}
              onChange={(e) => onChange({ ...value, text: { ...value.text, [side]: e.target.value } })} />
          </Field>
        ))}
      </fieldset>
    </div>
  );
}

const NO_SIZE: SizeText = { width: '', distance: '' };

function SizeFields({ id, placement, value, onChange }: { id: string; placement: AvicNotePlacement; value: SizeText; onChange: (v: SizeText) => void }) {
  const print = placement.medium === 'print';
  return (
    <fieldset className="grid grid-cols-1 gap-3 sm:grid-cols-2">
      <legend className="mb-1 text-sm text-fg">Size as {placement.name}. Leave it empty if it is not known yet; a verdict needs it.</legend>
      <Field label={print ? 'Printed width (mm)' : 'Width on screen (CSS px)'} htmlFor={`${id}-width`}>
        <input id={`${id}-width`} type="number" min={1} className={inputClass} value={value.width} onChange={(e) => onChange({ ...value, width: e.target.value })} />
      </Field>
      {print && (
        <Field label="Viewing distance (mm)" htmlFor={`${id}-distance`}>
          <input id={`${id}-distance`} type="number" min={1} className={inputClass} value={value.distance} onChange={(e) => onChange({ ...value, distance: e.target.value })} />
        </Field>
      )}
    </fieldset>
  );
}

function NewNote({ projectId, data, placement, size, onSaved }: { projectId: string; data: AvicNotesResponse; placement: AvicNotePlacement; size: Size; onSaved: () => void }) {
  const runner = useRunner();
  const latest = data.proofs[data.proofs.length - 1];
  const [chosen, setChosen] = useState(proofKey(latest));
  const [criterion, setCriterion] = useState('');
  const [viewing, setViewing] = useState(NO_SIZE);
  const [selection, setSelection] = useState<Selection>({ text: toText(START), element: data.elements[0] ?? '' });
  const proof = data.proofs.find((p) => proofKey(p) === chosen) ?? latest;
  const { region, reason } = parseRegion(selection.text);
  const stated = parseSize(viewing, placement.medium);
  const blocked = criterion.trim() === '' ? 'Write what must be true.' : reason ?? stated.reason;
  const save = () => runner.run('Pin note', async () => {
    if (!region) return;
    await createNote(projectId, proof, { criterion, elementId: selection.element || null, region, viewing: stated.size });
    setCriterion('');
    onSaved();
    return `Pinned to ${proofLabel(proof)}.`;
  });
  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
      <ProofImage projectId={projectId} proof={proof} region={region} {...size}
        onRegion={(r) => setSelection((s) => ({ ...s, text: toText(r) }))} />
      <div className="flex min-w-0 flex-col gap-3">
        <Field label="Proof" htmlFor="avic-note-proof">
          <select id="avic-note-proof" className={inputClass} value={proofKey(proof)} onChange={(e) => setChosen(e.target.value)}>
            {data.proofs.map((p) => <option key={proofKey(p)} value={proofKey(p)}>Version {p.svg_version}{p.current ? ' (latest)' : ''}</option>)}
          </select>
        </Field>
        <Field label="What must be true" htmlFor="avic-note-criterion">
          <textarea id="avic-note-criterion" className={inputClass} rows={3} maxLength={300} value={criterion} onChange={(e) => setCriterion(e.target.value)} />
        </Field>
        <RegionFields id="avic-note" value={selection} elements={data.elements} onChange={setSelection} />
        <SizeFields id="avic-note-size" placement={placement} value={viewing} onChange={setViewing} />
        <div className="flex flex-wrap items-center gap-3">
          <Button variant="primary" disabled={runner.busy || blocked !== null} onClick={save}>Pin note</Button>
          {blocked && <span className="text-sm text-fg" role="note">{blocked}</span>}
        </div>
        <RunnerOutput message={runner.message} error={runner.error} />
      </div>
    </div>
  );
}

function Side({ title, projectId, proof, region, shown, size, onRegion }:
  { title: string; projectId: string; proof: AvicProofRef; region: AvicNoteRegion | null; shown: number; size: Size; onRegion?: (r: AvicNoteRegion) => void }) {
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <h4 className="text-sm font-medium text-fg-strong">{title}: version {proof.svg_version}{' '}({proof.asset_id})</h4>
      {region && <ProofCrop projectId={projectId} proof={proof} region={region} shown={shown} {...size} />}
      <ProofImage projectId={projectId} proof={proof} region={region} onRegion={onRegion} {...size} />
    </div>
  );
}

function Check({ projectId, note, data, size, onChanged }: { projectId: string; note: AvicNote; data: AvicNotesResponse; size: Size; onChanged: () => void }) {
  const runner = useRunner();
  const [chosen, setChosen] = useState('');
  const [viewing, setViewing] = useState(NO_SIZE);
  const [marks, setMarks] = useState<Record<string, Selection>>({});
  const candidate = note.candidates.find((c) => proofKey(c.proof) === chosen) ?? note.candidates[0];
  if (!candidate) return <Side title="Noted on" projectId={projectId} proof={note.observed} region={note.target.region} shown={note.view.width_px} size={size} />;
  // A mark made by hand belongs to the version it was drawn on; another version starts again from the original place.
  const key = proofKey(candidate.proof);
  const mark = marks[key] ?? { text: toText(note.target.region), element: '' };
  const setMark = (next: Selection) => setMarks((m) => ({ ...m, [key]: next }));
  const review = reviewOf(note, candidate.proof);
  const byHand = candidate.target === null && review === null;
  const { region, reason } = parseRegion(mark.text);
  const shownRegion = review?.target.region ?? candidate.target?.region ?? region;
  const noteMark: NoteMark | null = byHand && region ? { elementId: mark.element || null, region } : null;
  const stated = parseSize(viewing, note.placement.medium);
  const noSize = note.size_question !== null && stated.size === null;
  const shown = note.view.width_px;
  const ready = data.reviewer.state === 'CONFIGURED';
  const ask = () => runner.run('Check this version', async () => {
    try {
      const open = review ?? (await reviewNote(projectId, note, candidate.proof, noteMark, note.size_question ? stated.size : null)).review;
      if (!open) throw new Error('The marked place was not found in this version. Mark it by hand.');
      if (!ready) return 'Review requested. It is waiting in the approval queue for another person.';
      const answer = await askAiReviewer(projectId, note, open.review_id);
      return answer.status === 'DECIDED' && answer.review ? verdictText(answer.review) : `No verdict, so the note stays open: ${answer.reasons.join('; ')}`;
    } catch (e) {
      if (e instanceof ServiceError && e.status === 409) throw new Error('This version was replaced, or it is already being checked or decided. The latest state is now loaded.');
      throw e;
    } finally {
      onChanged();
    }
  });
  const decided = review !== null && review.status !== 'PENDING';
  const waiting = review !== null && !decided && !ready;
  return (
    <div className="flex flex-col gap-3">
      {note.candidates.length > 1 && (
        <Field label="Check on" htmlFor={`check-${note.note_id}`}>
          <select id={`check-${note.note_id}`} className={inputClass} value={proofKey(candidate.proof)} onChange={(e) => setChosen(e.target.value)}>
            {note.candidates.map((c) => <option key={proofKey(c.proof)} value={proofKey(c.proof)}>{proofLabel(c.proof)}</option>)}
          </select>
        </Field>
      )}
      <p className="text-sm text-fg-strong" role="note">{viewText(note.view)}</p>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <Side title="Noted on" projectId={projectId} proof={note.observed} region={note.target.region} shown={shown} size={size} />
        <Side title="Check" projectId={projectId} proof={candidate.proof} region={shownRegion} shown={shown} size={size}
          onRegion={byHand ? (r) => setMark({ ...mark, text: toText(r) }) : undefined} />
      </div>
      {byHand && (
        <>
          <p className="text-sm text-fg-strong" role="note">Mark the place again: {candidate.reanchor_reason}. The original mark is kept.</p>
          <RegionFields id={`mark-${note.note_id.slice(0, 8)}`} value={mark} elements={data.elements} onChange={setMark} />
        </>
      )}
      {note.size_question && (
        <>
          <p className="text-sm text-fg-strong" role="note">{note.size_question}</p>
          <SizeFields id={`size-${note.note_id.slice(0, 8)}`} placement={note.placement} value={viewing} onChange={setViewing} />
        </>
      )}
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="primary" disabled={runner.busy || decided || waiting || noSize || (byHand && reason !== null)} onClick={ask}>
          {ready ? 'Ask the AI reviewer' : 'Request a review'}
        </Button>
        <span className="text-sm text-fg" role="note">
          {decided ? 'This version already has a verdict.' : byHand && reason ? reason : noSize ? stated.reason ?? 'Give the size first.'
            : ready ? `${data.reviewer.model} on this host gives the verdict.` : `AI reviewer off: ${data.reviewer.reason}. Another person can decide in the approval queue.`}
        </span>
      </div>
      <RunnerOutput message={runner.message} error={runner.error} />
    </div>
  );
}

function sizeText(note: AvicNote): string {
  const size = note.viewing ?? note.reviews[0]?.viewing;
  if (!size) return ' (size not known)';
  return size.display_width_css_px !== null ? `, ${size.display_width_css_px} px wide` : `, printed ${size.print_width_mm} mm wide, seen from ${size.viewing_distance_mm} mm`;
}

function NoteItem(props: { projectId: string; note: AvicNote; data: AvicNotesResponse; size: Size; onChanged: () => void }) {
  const { note } = props;
  const [open, setOpen] = useState(false);
  return (
    <li className="flex flex-col gap-3 rounded-md border border-line p-4" data-testid="avic-note">
      <p className="whitespace-pre-wrap break-words text-sm font-medium text-fg-strong">{note.criterion}</p>
      <p className="text-xs text-fg">Pinned by {note.author} to {proofLabel(note.observed)}, for {note.placement.name}{sizeText(note)}</p>
      {note.reviews.map((r) => (
        <div key={r.review_id} className="flex flex-col items-start gap-1 text-sm text-fg-strong">
          <Badge wrap label={verdictText(r)} tone={!r.current || r.status === 'PENDING' ? 'neutral' : r.status === 'MET' ? 'success' : 'danger'} />
          {r.judgement && <p className="break-words text-xs text-fg">{r.judgement.model}: {r.judgement.reason}</p>}
        </div>
      ))}
      <div><Button aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Hide proofs' : note.candidates.length ? 'Check on a later version' : 'Show proof'}</Button></div>
      {open && <Check {...props} />}
    </li>
  );
}

export function VisualNotes({ projectId, assetId, version, width, height }: { projectId: string; assetId: string; version: string } & Size) {
  const loaded = useLoad(() => getNotes(projectId, assetId), [projectId, assetId]);
  // A saved version elsewhere on the page must refresh the list without dropping what is being typed here.
  const [seen, setSeen] = useState(version);
  if (seen !== version) { setSeen(version); loaded.reload(); }
  const [adding, setAdding] = useState(false);
  const size = { width, height };
  return (
    <Card title="Visual notes" id="avic-notes" description="Pin what must be true to one exact proof, then check it on a later version. A verdict does not approve the artwork.">
      {loaded.error && <ErrorNote error={loaded.error} onRetry={loaded.reload} />}
      {!loaded.data ? !loaded.error && <Skeleton lines={4} /> : (
        <>
          {loaded.data.notes.length === 0 && <p className="text-sm text-fg">No notes on this artwork yet.</p>}
          <ul className="flex flex-col gap-3">
            {loaded.data.notes.map((n) => <NoteItem key={n.note_id} projectId={projectId} note={n} data={loaded.data as AvicNotesResponse} size={size} onChanged={loaded.reload} />)}
          </ul>
          <div><Button aria-expanded={adding} disabled={!loaded.data.placement} onClick={() => setAdding(!adding)}>{adding ? 'Close' : 'Add a note'}</Button></div>
          {adding && loaded.data.placement && <NewNote projectId={projectId} data={loaded.data} placement={loaded.data.placement} size={size} onSaved={loaded.reload} />}
        </>
      )}
    </Card>
  );
}
