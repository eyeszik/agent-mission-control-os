"use client";

import { useCallback, useEffect, useState } from 'react';
import type { ResearchInvalidation, ResearchRegeneration, ResearchSweep } from '@amc/shared';
import { invalidateStaleResearch, researchRegeneration, sweepResearch } from '../../../lib/api/vnexus';
import { healthSummary, invalidationSummary, researchHealth, staleReason, sweepSummary } from '../../../lib/design/vnexus-research';
import { useVnexusStore } from '../../../lib/stores/vnexusStore';
import { Badge, Panel, StatusLine, buttonClass, short, useAction } from './ui';

// A13: is the research an approved genome cites still approved, and what was built on it if not?
// Invalidating marks stored outputs so release refuses them; it never approves, revokes or regenerates.

const HEALTH_BADGE = {
  STALE: { value: 'BLOCKING', label: 'stale' },
  CURRENT: { value: 'PASSED', label: 'current' },
  NOTHING_CITED: { value: 'NONE', label: 'nothing cited' },
} as const;

export function ResearchHealthLine({ plan }: { plan: ResearchRegeneration }) {
  const badge = HEALTH_BADGE[researchHealth(plan)];
  return <p className="flex flex-wrap items-center gap-2 text-xs text-zinc-300"><Badge value={badge.value} label={badge.label} /> {healthSummary(plan)}</p>;
}

export function StaleResearchList({ plan }: { plan: ResearchRegeneration }) {
  if (plan.stale_evidence.length === 0) return null;
  const affected = plan.impact.affected;
  return (
    <div className="flex flex-col gap-3 text-xs">
      <ul aria-label="Stale research" className="flex flex-col gap-2">
        {plan.stale_evidence.map((s) => (
          <li key={`${s.evidence_node_id}:${s.genome_version_node_id}`} className="border-t border-zinc-800 pt-2 flex flex-col gap-1">
            <span className="flex flex-wrap items-center gap-2"><Badge value="WARNING" label={s.status} /><code className="text-zinc-200 break-all">{s.ref}</code></span>
            <span className="text-zinc-300">{staleReason(s.status)}</span>
            <span className="text-zinc-400 break-words">Genome values to revise: {s.keys.join(', ') || 'none recorded'} (version {short(s.genome_version_id)}, project {s.project_id})</span>
          </li>
        ))}
      </ul>
      <div>
        <p className="text-zinc-400">Built on it ({affected.length})</p>
        {affected.length === 0 ? <p className="text-zinc-400">Nothing stored derives from these genome versions.</p>
          : <ul tabIndex={0} aria-label="Affected outputs" className="max-h-48 overflow-auto focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-emerald-500/60">{affected.map((a) => <li key={a.node_id} className="text-zinc-300 break-words">{a.kind}: {a.label}</li>)}</ul>}
      </div>
    </div>
  );
}

export function ResearchFreshnessPanel() {
  const brandId = useVnexusStore((s) => s.brandId) as string;
  const setArea = useVnexusStore((s) => s.setArea);
  const [plan, setPlan] = useState<ResearchRegeneration | null>(null);
  const [result, setResult] = useState<ResearchInvalidation | null>(null);
  const { state, run, busy } = useAction();
  const load = useCallback(async () => {
    setPlan(null); setResult(null);
    const next = await run('Checking cited research', () => researchRegeneration(brandId), () => 'Research check complete');
    if (next) setPlan(next);
  }, [brandId, run]);
  useEffect(() => { void load(); }, [load]);
  const invalidate = async () => {
    const done = await run('Invalidating outputs', () => invalidateStaleResearch(brandId), invalidationSummary);
    if (done) setResult(done);
  };
  const stale = plan?.status === 'REGENERATION_REQUIRED';
  return (
    <Panel title="Cited research" description="Checks every research source an approved genome cites. If one was revised or withdrawn, production from that genome is refused until the genome is revised."
      actions={<button type="button" className={buttonClass} disabled={busy} onClick={() => void load()}>Check again</button>}>
      <StatusLine state={state} />
      {plan && <ResearchHealthLine plan={plan} />}
      {plan && <StaleResearchList plan={plan} />}
      {stale && (
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" className={buttonClass} onClick={() => setArea('genome')}>Revise brand genome</button>
          <button type="button" className={buttonClass} disabled={busy || plan.impact.affected.length === 0 || result !== null} onClick={() => void invalidate()}>Invalidate affected outputs</button>
          <span className="text-[11px] text-zinc-400">Invalidated outputs cannot be released until they are rebuilt. Approvals are not changed.</span>
        </div>
      )}
    </Panel>
  );
}

function SweepResult({ sweep }: { sweep: ResearchSweep }) {
  const setBrand = useVnexusStore((s) => s.setBrand);
  if (sweep.results.length + sweep.skipped.length === 0) return null;
  return (
    <ul aria-label="Sweep results" className="flex flex-col gap-1 text-xs">
      {sweep.results.map((r) => (
        <li key={r.brand_id} className="flex flex-wrap items-center gap-2 text-zinc-300">
          <button type="button" className={buttonClass} onClick={() => setBrand(r.brand_id)}>Open {r.brand_id}</button> {invalidationSummary(r)}
        </li>
      ))}
      {sweep.skipped.map((s) => <li key={s.brand_id} className="flex flex-wrap items-center gap-2 text-zinc-300"><Badge value="WARNING" label={s.reason} /> {s.brand_id} was not checked</li>)}
    </ul>
  );
}

/** Tenant-wide, so it needs no selected brand and stays mounted while the operator opens each affected one. */
export function ResearchSweepPanel() {
  const [step, setStep] = useState<'idle' | 'confirm' | 'cancelled'>('idle');
  const [sweep, setSweep] = useState<ResearchSweep | null>(null);
  const { state, run, busy } = useAction();
  const start = async () => {
    setStep('idle'); setSweep(null);
    const done = await run('Sweeping all brands', sweepResearch, sweepSummary);
    if (done) setSweep(done);
  };
  return (
    <Panel title="Research sweep, all brands" description="Runs the same check on every brand and invalidates outputs built on stale research. Needs write access to all projects.">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        {step !== 'confirm' ? <button type="button" autoFocus={step === 'cancelled'} className={buttonClass} disabled={busy} onClick={() => setStep('confirm')}>Sweep all brands</button> : (
          <>
            <span className="text-zinc-300">Invalidate stale outputs in every brand?</span>
            <button type="button" autoFocus className={buttonClass} onClick={() => void start()}>Confirm sweep</button>
            <button type="button" className={buttonClass} onClick={() => setStep('cancelled')}>Cancel</button>
          </>
        )}
      </div>
      <StatusLine state={state} />
      {sweep && <SweepResult sweep={sweep} />}
    </Panel>
  );
}
