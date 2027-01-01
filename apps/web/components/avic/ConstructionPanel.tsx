"use client";

import { useState } from 'react';
import type { AvicAssetView, AvicAxis, AvicComparison, AvicConstruction, AvicParameter, AvicRegion } from '@amc/shared';
import {
  adjustConstruction, compareConstructions, fetchPackage, getConstruction, previewChange, reconstructConstruction,
} from '../../lib/api/avic';
import { ServiceError } from '../../lib/api/client';
import { changeBlockedReason, nameBlockedReason, parameterHint, parameterLabel, rebuildMessage, regionLabel } from '../../lib/avic/construction';
import { Badge, Button, Card, ErrorNote, Field, KeyValue, RunnerOutput, Skeleton, inputClass, useLoad, useRunner } from '../agency/ui';
import { AssetImage } from './AssetImage';
import { VisualNotes } from './VisualNotes';

// Controls for an asset built from a recipe: change one parameter, look at the effect first, compare alternatives,
// trace a region to the brief, rebuild it independently and download the verified package. Every control calls a real
// route or is disabled with its reason.

interface PanelProps { view: AvicAssetView; construction: AvicConstruction; onChanged: () => void }

function ComparisonResult({ result, labels }: { result: AvicComparison; labels: [string, string] }) {
  const same = Object.values(result.identity).every(Boolean);
  return (
    <div className="flex flex-col gap-3" data-testid="avic-comparison">
      <KeyValue items={[
        ['Result', <Badge key="v" label={result.verdict === 'CONTROLLED' ? 'Only the declared change' : result.verdict === 'IDENTICAL' ? 'No difference' : 'Unexpected change'}
          tone={result.verdict === 'NOT_CONTROLLED' ? 'danger' : 'success'} />],
        ['Changed', result.declared.map((d) => `${d.parameter}: ${String(d.before)} → ${String(d.after)} ${d.unit}`).join('; ') || 'nothing'],
        ['Parts redrawn', `${result.changed_objects.length} of ${result.changed_objects.length + result.unchanged_objects}`],
        ['Largest move', `${result.largest_shift_px} px`],
        ['Protected parts', result.protected_changed.length ? `Changed: ${result.protected_changed.join(', ')}` : 'Unchanged'],
        ['Word, colours, size, letterforms', same ? 'Unchanged' : 'Changed'],
        ['Rendered', result.rendered.status === 'MEASURED' ? result.rendered.detail : 'Not rendered: only the geometry was compared'],
      ]} />
      {result.brief_departures.length > 0 && <ErrorNote error={`This would be refused: ${result.brief_departures.join('; ')}`} />}
      {labels[1] && <p className="text-xs text-fg">{labels[0]} compared with {labels[1]}</p>}
    </div>
  );
}

function ParameterInput({ parameter, text, onText }: { parameter: AvicParameter; text: string; onText: (v: string) => void }) {
  return (
    <Field label="Value" htmlFor="avic-parameter-value" hint={parameterHint(parameter)}>
      {parameter.choices ? (
        <select id="avic-parameter-value" className={inputClass} value={text} onChange={(e) => onText(e.target.value)}>
          {parameter.choices.map((c) => <option key={c} value={String(c)}>{c}</option>)}
        </select>
      ) : (
        <input id="avic-parameter-value" className={inputClass} type="number" value={text} min={parameter.minimum ?? undefined}
          max={parameter.maximum ?? undefined} step={parameter.step ?? undefined} onChange={(e) => onText(e.target.value)} />
      )}
    </Field>
  );
}

function Adjust({ view, construction, onChanged, onCreated, taken }: PanelProps & { onCreated: (id: string) => void; taken: string[] }) {
  const runner = useRunner();
  const [axis, setAxis] = useState<AvicAxis>(construction.parameters[0].name);
  const parameter = construction.parameters.find((p) => p.name === axis) ?? construction.parameters[0];
  const [text, setText] = useState(String(parameter.value));
  const [locks, setLocks] = useState<AvicAxis[]>(construction.parameters.filter((p) => p.locked).map((p) => p.name));
  const [name, setName] = useState('');
  const [effect, setEffect] = useState<AvicComparison | null>(null);
  const reason = changeBlockedReason(parameter, text, locks.includes(axis));
  const nameReason = nameBlockedReason(name, taken);
  const change = { axis, value: Number(text), lockedAxes: locks };
  const choose = (p: AvicParameter) => { setAxis(p.name); setText(String(p.value)); setEffect(null); runner.clear(); };
  const save = (saveAs: string | null) => runner.run(saveAs ? 'Save alternative' : 'Save new version', async () => {
    try {
      const r = await adjustConstruction(view.project_id, view.asset_id, change, view.svg_sha256, saveAs);
      if (r.status !== 'EVALUATED') return `Nothing was saved: ${(r.reasons ?? []).join('; ')}`;
      if (saveAs) onCreated(saveAs); else onChanged();
      return saveAs ? `Saved as ${saveAs}. It needs its own approval.` : 'Saved as a new version. It needs a new approval.';
    } catch (e) {
      if (!(e instanceof ServiceError && e.status === 409)) throw e;
      onChanged();
      throw new Error('This asset changed after you opened it. The latest version is now loaded; review it and try again.');
    }
  });
  return (
    <Card title="Change one parameter" id="avic-adjust" description="Everything else stays fixed. The saved version is rendered and checked before it is stored.">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <Field label="Parameter" htmlFor="avic-parameter">
          <select id="avic-parameter" className={inputClass} value={axis}
            onChange={(e) => { const p = construction.parameters.find((x) => x.name === e.target.value); if (p) choose(p); }}>
            {construction.parameters.map((p) => <option key={p.name} value={p.name}>{parameterLabel(p.name)} (now {p.value})</option>)}
          </select>
        </Field>
        <ParameterInput parameter={parameter} text={text} onText={(v) => { setText(v); setEffect(null); }} />
      </div>
      <label className="inline-flex min-h-9 items-center gap-2 text-sm text-fg-strong">
        <input type="checkbox" checked={locks.includes(axis)} className="size-4"
          onChange={(e) => setLocks(e.target.checked ? [...locks, axis] : locks.filter((l) => l !== axis))} />
        Lock {parameterLabel(axis).toLowerCase()}. Saved with the next version.
      </label>
      <div className="flex flex-wrap items-center gap-3">
        <Button disabled={runner.busy || reason !== null} onClick={() => runner.run('Show effect', async () => {
          setEffect(await previewChange(view.project_id, view.asset_id, change));
          return 'Compared without rendering or saving.';
        })}>Show effect</Button>
        <Button disabled={runner.busy || text === String(parameter.value)} onClick={() => choose(parameter)}>Reset</Button>
        <Button disabled={runner.busy || reason !== null} onClick={() => save(null)}>Save as new version</Button>
        {reason && <span className="text-sm text-fg" role="note" data-testid="avic-change-blocked">{reason}</span>}
      </div>
      <div className="flex flex-wrap items-end gap-3">
        <Field label="Alternative name" htmlFor="avic-alternative">
          <input id="avic-alternative" className={inputClass} value={name} maxLength={40} onChange={(e) => setName(e.target.value)} />
        </Field>
        <Button variant="primary" disabled={runner.busy || reason !== null || nameReason !== null} onClick={() => save(name)}>Save as alternative</Button>
        {name !== '' && nameReason && <span className="text-sm text-fg" role="note">{nameReason}</span>}
      </div>
      <RunnerOutput message={runner.message} error={runner.error} />
      {effect && <ComparisonResult result={effect} labels={['', '']} />}
    </Card>
  );
}

function Compare({ view, construction }: PanelProps) {
  const runner = useRunner();
  const [other, setOther] = useState(construction.comparable[0] ?? '');
  const [result, setResult] = useState<AvicComparison | null>(null);
  const chosen = construction.comparable.includes(other) ? other : construction.comparable[0] ?? '';
  return (
    <Card title="Compare alternatives" id="avic-compare" description="Measured on both drawings and both previews. Nothing is stored.">
      {chosen === '' ? <p className="text-sm text-fg">No alternative of this brief yet. Save one above.</p> : (
        <>
          <Field label="Compare with" htmlFor="avic-compare-with">
            <select id="avic-compare-with" className={inputClass} value={chosen} onChange={(e) => { setOther(e.target.value); setResult(null); }}>
              {construction.comparable.map((a) => <option key={a} value={a}>{a}</option>)}
            </select>
          </Field>
          <div className="grid grid-cols-2 gap-3">
            <AssetImage projectId={view.project_id} assetId={view.asset_id} version={view.evaluation.png_sha256 ?? ''} alt={`${view.asset_id}, open now`}
              width={view.width} height={view.height} />
            <AssetImage projectId={view.project_id} assetId={chosen} version={chosen} alt={`${chosen}, the alternative`}
              width={view.width} height={view.height} />
          </div>
          <div><Button disabled={runner.busy} onClick={() => runner.run('Compare', async () => {
            setResult(await compareConstructions(view.project_id, view.asset_id, chosen));
            return 'Compared.';
          })}>Compare</Button></div>
        </>
      )}
      <RunnerOutput message={runner.message} error={runner.error} />
      {result && <ComparisonResult result={result} labels={[view.asset_id, result.candidate ?? '']} />}
    </Card>
  );
}

const ORIGIN = { USER_REQUIREMENT: 'Asked for in the brief', DERIVED_FROM_RECIPE: 'Follows from the recipe', UNKNOWN: 'UNKNOWN' } as const;

function RegionDetail({ region, construction }: { region: AvicRegion; construction: AvicConstruction }) {
  const lines = construction.compact_prompt.split('\n');
  return (
    <div className="flex flex-col gap-3" data-testid="avic-region">
      <KeyValue items={[
        ['Origin', ORIGIN[region.origin]],
        ['Colour', region.brand_colour],
        ['Made by', region.operators.join(', ') || 'UNKNOWN'],
        ['Parameters', Object.entries(region.parameters).map(([k, v]) => `${k} ${v}`).join(', ') || 'none'],
        ['Checks', Object.entries(region.checks).map(([k, v]) => `${k}: ${v}`).join(', ') || 'none'],
        ['Protected', region.protected ? 'Yes' : 'No'],
      ]} />
      {region.requirements.map((r) => (
        <div key={r.requirement_id} className="border-t border-line pt-2 text-sm">
          <p className="text-fg-strong">{r.text}</p>
          <p className="break-words font-mono text-xs text-fg">{r.compact_line ? lines[r.compact_line - 1] : 'Prompt line: UNKNOWN'}</p>
        </div>
      ))}
    </div>
  );
}

function Inspect({ construction }: PanelProps) {
  const [regionId, setRegionId] = useState(construction.regions.find((r) => r.region_id.startsWith('letter-'))?.region_id ?? '');
  const region = construction.regions.find((r) => r.region_id === regionId) ?? construction.regions[0];
  const m = construction.mapping;
  return (
    <Card title="Where each part comes from" id="avic-inspect"
      description={`${m.mapped_mandatory} of ${m.mandatory} mandatory requirements are in the short prompt; ${m.detected_losses.length} lost.`}>
      <Field label="Part" htmlFor="avic-region-select">
        <select id="avic-region-select" className={inputClass} value={region.region_id} onChange={(e) => setRegionId(e.target.value)}>
          {construction.regions.map((r) => <option key={r.region_id} value={r.region_id}>{regionLabel(r.region_id)}</option>)}
        </select>
      </Field>
      <RegionDetail region={region} construction={construction} />
    </Card>
  );
}

function Deliver({ view, construction, onChanged }: PanelProps) {
  const runner = useRunner();
  const [include, setInclude] = useState<string[]>([]);
  const receipt = construction.reconstruction;
  const verified = receipt?.status === 'VERIFIED';
  const download = () => runner.run('Download package', async () => {
    const { blob, sha256 } = await fetchPackage(view.project_id, view.asset_id, include);
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = `${view.asset_id}.zip`; a.click();
    URL.revokeObjectURL(url);
    return `Downloaded. SHA-256 ${sha256 ?? 'not reported'}`;
  });
  return (
    <Card title="Rebuild and package" id="avic-deliver"
      description="A separate process rebuilds the drawing from its recipe alone. The package is a local download; it is not an approval or a release.">
      <KeyValue items={[
        ['Rebuild of this version', receipt ? <Badge key="r" label={verified ? 'Verified' : receipt.status} tone={verified ? 'success' : 'danger'} /> : 'Not run'],
        ['Drawing', receipt?.svg_class === 'BYTE_IDENTICAL' ? 'Identical bytes' : 'Not verified'],
        ['Preview', receipt?.preview_class === 'BYTE_IDENTICAL' ? 'Identical bytes' : receipt?.preview_class === 'DETERMINISTIC_PIPELINE'
          ? 'Same within the renderer tolerance' : 'Not verified'],
        ['Approval', construction.approval_state === 'APPROVED' ? 'Approved' : 'This version is not approved'],
      ]} />
      {construction.comparable.length > 0 && (
        <fieldset className="flex flex-col gap-1">
          <legend className="text-sm font-medium text-fg-strong">Alternatives to include</legend>
          {construction.comparable.map((a) => (
            <label key={a} className="inline-flex min-h-9 items-center gap-2 text-sm text-fg-strong">
              <input type="checkbox" className="size-4" checked={include.includes(a)}
                onChange={(e) => setInclude(e.target.checked ? [...include, a] : include.filter((x) => x !== a))} />{a}
            </label>
          ))}
        </fieldset>
      )}
      <div className="flex flex-wrap items-center gap-3">
        <Button disabled={runner.busy} onClick={() => runner.run('Rebuild', async () => {
          const r = await reconstructConstruction(view.project_id, view.asset_id);
          onChanged();
          return rebuildMessage(r);
        })}>Rebuild independently</Button>
        <Button variant="primary" disabled={runner.busy || !verified} onClick={download}>Download package</Button>
        {!verified && <span className="text-sm text-fg" role="note">The package needs a verified rebuild of this version.</span>}
      </div>
      <RunnerOutput message={runner.message} error={runner.error} />
    </Card>
  );
}

interface ConstructionProps { view: AvicAssetView; taken: string[]; onChanged: () => void; onCreated: (id: string) => void }

export function ConstructionPanel(props: ConstructionProps) {
  const { view } = props;
  // The notes stay mounted while a new version loads: a half-written note belongs to the proof it names, not to the latest.
  return (
    <>
      <VersionCards {...props} />
      <VisualNotes projectId={view.project_id} assetId={view.asset_id} version={view.svg_sha256} width={view.width} height={view.height} />
    </>
  );
}

function VersionCards({ view, taken, onChanged, onCreated }: ConstructionProps) {
  const loaded = useLoad(() => getConstruction(view.project_id, view.asset_id), [view.project_id, view.asset_id, view.svg_sha256]);
  if (loaded.error) return <ErrorNote error={loaded.error} onRetry={loaded.reload} />;
  if (!loaded.data) return <Skeleton lines={6} />;
  const changed = () => { loaded.reload(); onChanged(); };
  const props = { view, construction: loaded.data, onChanged: changed };
  // Keyed by version: a parameter, lock or comparison belongs to the version it was made against.
  const key = loaded.data.recipe_hash;
  return (
    <>
      <Adjust key={`a-${key}`} {...props} taken={taken} onCreated={onCreated} />
      <Compare key={`c-${key}`} {...props} />
      <Inspect key={`i-${key}`} {...props} />
      <Deliver key={`d-${key}`} {...props} />
    </>
  );
}
