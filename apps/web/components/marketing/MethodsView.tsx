"use client";

import { useMemo, useState } from 'react';
import type { MarketingBriefSummary, MarketingCatalog, MarketingRoute } from '@amc/shared';
import { createMethodBrief, getMethodBrief, getMethodCatalog, listMethodBriefs, previewMethods, type MethodRequest } from '../../lib/api/marketing';
import { listBrands } from '../../lib/api/vnexus';
import { ROUTE_EXPLANATION } from '../../lib/marketing/status';
import { useAgencyStore } from '../../lib/stores/agencyStore';
import { Badge, Button, Card, Empty, ErrorNote, Field, Hash, KeyValue, RunnerOutput, Skeleton, focusRing, inputClass, useLoad, useRunner } from '../agency/ui';

const DEFAULT_ROLE = 'copywriter';
const words = (value: string) => value.replace(/[-_]/g, ' ');

function RoutePreview({ route }: { route: MarketingRoute }) {
  return (
    <div role="status" className="flex flex-col gap-2 rounded-md border border-line-strong p-3 text-sm">
      <p className="text-fg-strong">{ROUTE_EXPLANATION[route.status]}</p>
      {route.selected.length > 0 && (
        <ul className="flex flex-wrap gap-2">
          {route.selected.map((s) => <li key={s.method_id}><Badge tone="info" label={words(s.method_id)} /></li>)}
        </ul>
      )}
      <p className="text-xs text-fg">
        {route.identity.approved ? 'Approved brand identity applied.' : 'No approved brand identity applied.'}
      </p>
    </div>
  );
}

function RequestForm({ projectId, catalog, onCreated }: { projectId: string; catalog: MarketingCatalog; onCreated: (id: string) => void }) {
  const brands = useLoad(listBrands, []);
  const [objective, setObjective] = useState('');
  const [role, setRole] = useState(DEFAULT_ROLE);
  const [brand, setBrand] = useState('');
  const [route, setRoute] = useState<MarketingRoute | null>(null);
  const runner = useRunner();
  const roles = useMemo(() => [...new Set(catalog.methods.flatMap((m) => m.roles))].sort(), [catalog]);
  const request = (): MethodRequest => ({ objective: objective.trim(), role_id: role, ...(brand ? { brand_id: brand } : {}) });
  const changed = <T,>(set: (v: T) => void) => (value: T) => { set(value); setRoute(null); runner.clear(); };
  const preview = () => runner.run('Preview', async () => { setRoute(await previewMethods(projectId, request())); return ''; });
  const create = () => runner.run('Create brief', async () => {
    const made = await createMethodBrief(projectId, request());
    onCreated(made.artifact_id);
    return made.action === 'reused_unchanged' ? 'This brief already exists' : `Brief saved as version ${made.version}`;
  });
  const idle = !runner.busy && objective.trim().length > 0;
  return (
    <form className="flex flex-col gap-4" onSubmit={(e) => { e.preventDefault(); preview(); }}>
      <Field label="Objective" htmlFor="method-objective" hint="The marketing task, in your own words.">
        <textarea id="method-objective" required rows={3} maxLength={4000} value={objective}
          onChange={(e) => changed(setObjective)(e.target.value)} className={inputClass} />
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Role" htmlFor="method-role" hint="A role can only use methods its contract allows.">
          <select id="method-role" value={role} onChange={(e) => changed(setRole)(e.target.value)} className={inputClass}>
            {roles.map((r) => <option key={r} value={r}>{words(r)}</option>)}
          </select>
        </Field>
        <Field label="Brand identity" htmlFor="method-brand" hint={brands.error ?? 'Only an approved genome counts.'}>
          <select id="method-brand" value={brand} onChange={(e) => changed(setBrand)(e.target.value)} className={inputClass}>
            <option value="">No brand</option>
            {(brands.data ?? []).map((b) => <option key={b.brand_id} value={b.brand_id}>{b.display_name}</option>)}
          </select>
        </Field>
      </div>
      <div className="flex flex-wrap gap-2">
        <Button type="submit" variant="secondary" disabled={!idle}>Preview match</Button>
        <Button variant="primary" disabled={!idle} onClick={create}>Create brief</Button>
      </div>
      {route && <RoutePreview route={route} />}
      <RunnerOutput message={runner.message} error={runner.error} />
    </form>
  );
}

function BriefDetail({ projectId, artifactId }: { projectId: string; artifactId: string }) {
  const detail = useLoad(() => getMethodBrief(projectId, artifactId), [projectId, artifactId]);
  if (detail.error) return <ErrorNote error={detail.error} onRetry={detail.reload} />;
  if (!detail.data || detail.data.artifact_id !== artifactId) return <Skeleton lines={4} />;
  const { brief, version, content_hash, identity_current } = detail.data;
  return (
    <div className="flex flex-col gap-4">
      {identity_current === false && (
        <p role="status" className="rounded-md border border-status-warning p-3 text-sm text-status-warning">
          The brand identity changed after this brief was written. Create the brief again to bring it up to date.
        </p>
      )}
      <KeyValue items={[
        ['Role', words(brief.role_id)],
        ['Version', String(version)],
        ['Content hash', <Hash key="hash" value={content_hash} />],
        ['Brand identity', brief.identity.approved ? (brief.identity.brand_id ?? '') : 'None applied'],
      ]} />
      <ul className="flex flex-col divide-y divide-line rounded-md border border-line">
        {brief.methods.map((m) => (
          <li key={m.method_id} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2">
            <div className="min-w-0">
              <p className="text-sm text-fg-strong">{words(m.method_id)}</p>
              <p className="text-xs text-fg">Produces {words(m.artifact_type)} · needs {m.required_inputs.map(words).join(', ') || 'nothing else'}</p>
            </div>
            <Badge tone={m.procedure_status === 'LOADED' ? 'success' : 'warning'}
              label={m.procedure_status === 'LOADED' ? 'Procedure verified' : 'Procedure not loaded'} />
          </li>
        ))}
      </ul>
    </div>
  );
}

function BriefList({ briefs, open, onOpen }: { briefs: MarketingBriefSummary[]; open: string | null; onOpen: (id: string) => void }) {
  if (briefs.length === 0) return <Empty title="No briefs yet">Describe a task above and create the first one.</Empty>;
  return (
    <ul className="flex flex-col gap-2">
      {briefs.map((b) => (
        <li key={b.artifact_id}>
          <button type="button" aria-pressed={open === b.artifact_id} onClick={() => onOpen(b.artifact_id)}
            className={`flex w-full flex-col gap-1 rounded-md border px-3 py-2 text-left ${focusRing} ${open === b.artifact_id ? 'border-accent bg-surface-raised' : 'border-line hover:bg-surface-raised'}`}>
            <span className="line-clamp-2 text-sm text-fg-strong">{b.objective}</span>
            <span className="text-xs text-fg">{b.method_ids.map(words).join(', ')} · version {b.version}</span>
          </button>
        </li>
      ))}
    </ul>
  );
}

function Catalog({ catalog }: { catalog: MarketingCatalog }) {
  const [query, setQuery] = useState('');
  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return catalog.methods.filter((m) => `${words(m.method_id)} ${words(m.category)}`.toLowerCase().includes(q));
  }, [catalog, query]);
  return (
    <div className="flex flex-col gap-3">
      <Field label="Filter methods" htmlFor="method-filter">
        <input id="method-filter" type="search" value={query} onChange={(e) => setQuery(e.target.value)} className={inputClass} />
      </Field>
      <p role="status" className="text-xs text-fg">{shown.length} of {catalog.methods.length} methods</p>
      <ul className="flex max-h-96 flex-col divide-y divide-line overflow-auto rounded-md border border-line" tabIndex={0} aria-label="Marketing methods">
        {shown.map((m) => (
          <li key={m.method_id} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2">
            <div className="min-w-0">
              <p className="text-sm text-fg-strong">{words(m.method_id)}</p>
              <p className="text-xs text-fg">{words(m.category.toLowerCase())} · {m.roles.map(words).join(', ')}</p>
            </div>
            {m.identity_required && <Badge tone="neutral" label="Needs approved brand" />}
          </li>
        ))}
      </ul>
    </div>
  );
}

function ProjectMethods({ projectId }: { projectId: string }) {
  const catalog = useLoad(() => getMethodCatalog(projectId), [projectId]);
  const briefs = useLoad(() => listMethodBriefs(projectId), [projectId]);
  const refresh = useAgencyStore((s) => s.refresh);
  const [open, setOpen] = useState<string | null>(null);
  if (catalog.error) return <ErrorNote error={catalog.error} onRetry={catalog.reload} />;
  if (!catalog.data) return <Skeleton lines={6} />;
  return (
    <div className="flex flex-col gap-6">
      {!catalog.data.source_configured && (
        <p role="status" className="rounded-md border border-status-warning p-3 text-sm text-status-warning">
          Procedure text is not configured on this server, so briefs record the method without its procedure.
        </p>
      )}
      <Card id="method-request" title="Match a marketing method" description="Routes a task to reviewed methods. It writes a brief; it does not generate or publish anything.">
        <RequestForm projectId={projectId} catalog={catalog.data} onCreated={(id) => { setOpen(id); refresh(); }} />
      </Card>
      <div className="grid gap-6 xl:grid-cols-2">
        <Card id="method-briefs" title="Method briefs" description="Saved in this project, newest first.">
          {briefs.error && <ErrorNote error={briefs.error} onRetry={briefs.reload} />}
          {!briefs.data && !briefs.error && <Skeleton lines={3} />}
          {briefs.data && <BriefList briefs={briefs.data.briefs} open={open} onOpen={setOpen} />}
          {open && <BriefDetail projectId={projectId} artifactId={open} />}
        </Card>
        <Card id="method-catalog" title="Method catalog">
          <Catalog catalog={catalog.data} />
        </Card>
      </div>
    </div>
  );
}

export function MethodsView() {
  const projectId = useAgencyStore((s) => s.projectId);
  if (!projectId) return <Empty title="No project selected">Create a project or pick one in the top bar.</Empty>;
  return <ProjectMethods key={projectId} projectId={projectId} />;
}
