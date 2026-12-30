"use client";

import { useState } from 'react';
import { confirmBrand, listMemory, proposeBrand } from '../../../lib/api/agencyOs';
import { BRAND_SUBJECT, PALETTE_KEYS, brandCanon, isHex, type BrandIdentity, type Palette } from '../../../lib/agency/brandCanon';
import { Button, ErrorNote, Field, RunnerOutput, inputClass, useLoad, useRunner } from '../ui';

const EMPTY: Palette = { primary: '', secondary: '', surface: '', text: '' };

function Identity({ label, brand }: { label: string; brand: BrandIdentity }) {
  return (
    <div>
      <p className="text-sm font-medium text-fg-strong">{label}: {brand.name}</p>
      <p className="text-xs text-fg">{PALETTE_KEYS.map((key) => `${key} ${brand.palette[key]}`).join(' · ')}</p>
    </div>
  );
}

/** The proposal on screen is the exact record that gets confirmed. */
export function WaitingBrand({ brand, userId, canApprove, busy, onConfirm }: {
  brand: BrandIdentity; userId: string | null; canApprove: boolean; busy: boolean; onConfirm: () => void;
}) {
  const mine = brand.by === userId;
  return (
    <div role="group" aria-label="Brand waiting to be confirmed" className="flex flex-col gap-2 rounded-md border border-line p-3">
      <Identity label="Waiting to be confirmed" brand={brand} />
      <p className="text-xs text-fg">{mine ? 'You proposed this, so another approver must confirm it.' : `Proposed by ${brand.by}. ${canApprove ? 'Check the name and colours before you confirm.' : 'An approver must confirm it.'}`}</p>
      {canApprove && <div><Button disabled={busy} onClick={onConfirm}>Confirm brand canon</Button></div>}
    </div>
  );
}

/** Mount under key={projectId}, like the drafts around it. */
export function BrandCanon({ projectId, userId, canApprove, hasBrandCore, onSaved }: {
  projectId: string; userId: string | null; canApprove: boolean; hasBrandCore: boolean; onSaved: () => void;
}) {
  const memory = useLoad(() => listMemory(projectId), [projectId]);
  const [name, setName] = useState('');
  const [palette, setPalette] = useState<Palette>(EMPTY);
  const runner = useRunner();
  const { confirmed, waiting } = brandCanon(memory.data ?? []);
  const ready = hasBrandCore && name.trim() !== '' && PALETTE_KEYS.every((key) => isHex(palette[key]));
  // Read again after a refusal too: the usual cause is that someone else has already decided.
  const step = (label: string, act: () => Promise<unknown>, done: string) => runner.run(label, async () => {
    try { await act(); } finally { memory.reload(); onSaved(); }
    return done;
  });
  return (
    <fieldset className="flex flex-col gap-3 rounded-md border border-line p-4">
      <legend className="px-1 text-sm font-medium text-fg-strong">Brand canon</legend>
      <p className="text-sm text-fg">Missions render only from a confirmed brand canon. One person proposes the name and colours, and a different person, an approver, confirms them.</p>
      {memory.error && <ErrorNote error={memory.error} onRetry={memory.reload} />}
      {confirmed && <Identity label="Confirmed" brand={confirmed} />}
      {waiting && <WaitingBrand brand={waiting} userId={userId} canApprove={canApprove} busy={runner.busy}
        onConfirm={() => step('Confirm brand canon', () => confirmBrand(projectId, waiting.memoryId), 'Brand canon confirmed')} />}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <Field label="Brand name" htmlFor="brand-name"><input id="brand-name" value={name} onChange={(e) => setName(e.target.value)} className={inputClass} /></Field>
        {PALETTE_KEYS.map((key) => (
          <Field key={key} label={`${key} colour`} hint="#rrggbb" htmlFor={`pal-${key}`}>
            <input id={`pal-${key}`} value={palette[key]} placeholder="#rrggbb" aria-invalid={palette[key] !== '' && !isHex(palette[key])}
              onChange={(e) => setPalette({ ...palette, [key]: e.target.value.trim() })} className={inputClass} />
          </Field>
        ))}
      </div>
      <Button disabled={runner.busy || !ready} onClick={() => step('Propose brand canon',
        () => proposeBrand(projectId, BRAND_SUBJECT, name.trim(), palette), 'Proposed. Another person must confirm it before missions can use it.')}>
        Propose brand canon
      </Button>
      {!hasBrandCore && <p className="text-xs text-fg">Save a brand core first; the canon cites it.</p>}
      <RunnerOutput message={runner.message} error={runner.error} />
    </fieldset>
  );
}
