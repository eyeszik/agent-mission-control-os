"use client";

import { useState } from 'react';
import { createFoundationArtifact, getLifecycle, getMe } from '../../../lib/api/agencyOs';
import { createProject, listProjectArtifacts } from '../../../lib/api/projects';
import { labelOf } from '../../../lib/agency/status';
import { useAgencyStore } from '../../../lib/stores/agencyStore';
import { Badge, Button, Card, Empty, ErrorNote, Field, RunnerOutput, Skeleton, inputClass, useLoad, useRunner } from '../ui';
import { AutomationPlanCard } from './AutomationPlanCard';
import { BrandCanon } from './BrandCanon';
import { ResearchCard } from './ResearchCard';

const FOUNDATION: { type: string; label: string; hint: string }[] = [
  { type: 'positioning_statement', label: 'Positioning', hint: 'Who it is for and why it matters, in your own words.' },
  { type: 'brand_platform', label: 'Brand platform', hint: 'Promise, values and proof points.' },
  { type: 'brand_core', label: 'Brand core', hint: 'Voice, colour story and typography direction, as prose.' },
];

/** Drafts for one project. Mount with key={projectId}: the text must never outlive the project it was typed for. */
function FoundationInputs({ projectId, userId, existing, canApprove, onSaved }: {
  projectId: string; userId: string | null; existing: ReadonlySet<string>; canApprove: boolean; onSaved: () => void;
}) {
  const [texts, setTexts] = useState<Record<string, string>>({});
  const runner = useRunner();
  return (
    <Card id="foundation" title="Strategy and identity inputs"
      description="Human-authored inputs the planner builds on. They are stored as project artifacts; the brand canon must be confirmed by someone other than the person who proposed it.">
      <div className="grid gap-4 lg:grid-cols-3">
        {FOUNDATION.map((f) => (
          <Field key={f.type} label={f.label} hint={existing.has(f.type) ? 'Already recorded (a new save makes a new artifact).' : f.hint} htmlFor={`f-${f.type}`}>
            <textarea id={`f-${f.type}`} rows={4} maxLength={5000} value={texts[f.type] ?? ''} onChange={(e) => setTexts({ ...texts, [f.type]: e.target.value })} className={inputClass} />
          </Field>
        ))}
      </div>
      <Button disabled={runner.busy || FOUNDATION.every((f) => !(texts[f.type] ?? '').trim())} onClick={() => runner.run('Save inputs', async () => {
        const saved: string[] = [];
        for (const f of FOUNDATION) {
          const text = (texts[f.type] ?? '').trim();
          if (text) { await createFoundationArtifact(projectId, f.type, text); saved.push(f.label); }
        }
        onSaved();
        return `Saved: ${saved.join(', ')}`;
      })}>Save inputs</Button>
      <BrandCanon projectId={projectId} userId={userId} canApprove={canApprove} hasBrandCore={existing.has('brand_core')} onSaved={onSaved} />
      <RunnerOutput message={runner.message} error={runner.error} />
    </Card>
  );
}

export function ProjectsView() {
  const projectId = useAgencyStore((s) => s.projectId);
  const setProject = useAgencyStore((s) => s.setProject);
  const refresh = useAgencyStore((s) => s.refresh);
  const me = useLoad(getMe, []);
  const lifecycle = useLoad(() => (projectId ? getLifecycle(projectId) : Promise.resolve(null)), [projectId]);
  const artifacts = useLoad(() => (projectId ? listProjectArtifacts(projectId) : Promise.resolve(null)), [projectId]);
  const [name, setName] = useState('');
  const runner = useRunner();
  const existing = new Set((artifacts.data?.artifacts ?? []).map((a) => a.artifact_type));
  const canApprove = me.data?.can.decide_approvals ?? false;
  const written = (type: string) => artifacts.data?.artifacts.find((a) => a.artifact_key === type) ?? null;
  const saved = () => { artifacts.reload(); lifecycle.reload(); };

  return (
    <div className="flex flex-col gap-6">
      <div className="grid gap-6 xl:grid-cols-3">
        <Card id="new-project" title="New project">
          <form className="flex flex-col gap-3" onSubmit={(e) => {
            e.preventDefault();
            runner.run('Create project', async () => { const r = await createProject({ display_name: name }); setProject(r.project.project_id); setName(''); refresh(); return `Created ${r.project.display_name}`; });
          }}>
            <Field label="Project name" htmlFor="project-name"><input id="project-name" required maxLength={120} value={name} onChange={(e) => setName(e.target.value)} className={inputClass} /></Field>
            <Button type="submit" variant="primary" disabled={runner.busy || !name.trim()}>Create project</Button>
          </form>
          <RunnerOutput message={runner.message} error={runner.error} />
        </Card>
        <div className="xl:col-span-2">
          <Card id="command-center" title="Project command center" description="Stages, blockers and evidence for the selected project.">
            {!projectId && <Empty title="No project selected">Create a project or pick one in the top bar.</Empty>}
            {lifecycle.error && <ErrorNote error={lifecycle.error} onRetry={lifecycle.reload} />}
            {projectId && !lifecycle.data && !lifecycle.error && <Skeleton lines={5} />}
            {lifecycle.data && (
              <ol className="flex flex-col divide-y divide-line">
                {lifecycle.data.stages.map((s) => (
                  <li key={s.stage} className="flex flex-wrap items-start justify-between gap-3 py-3">
                    <div className="min-w-0">
                      <p className="text-sm font-medium text-fg-strong">{labelOf(s.stage)}</p>
                      <p className="text-xs text-fg">{s.unmet.length ? `Waiting on ${s.unmet.map((u) => labelOf(u).toLowerCase()).join(', ')}` : s.evidence.slice(0, 2).join(' · ') || 'No evidence yet'}</p>
                    </div>
                    <Badge status={s.status} />
                  </li>
                ))}
              </ol>
            )}
            {lifecycle.data && lifecycle.data.stale_artifacts.length > 0 && (
              <p role="status" className="text-sm text-status-warning">{lifecycle.data.stale_artifacts.length} artifact(s) are stale because something they depend on changed.</p>
            )}
          </Card>
        </div>
      </div>

      {projectId && (
        <>
          <FoundationInputs key={`foundation:${projectId}`} projectId={projectId} userId={me.data?.user_id ?? null} existing={existing} canApprove={canApprove} onSaved={saved} />
          <ResearchCard key={`research:${projectId}`} projectId={projectId} canReview={canApprove} findings={written('research_brief')} onSaved={saved} />
          <AutomationPlanCard key={`automation:${projectId}`} projectId={projectId} current={written('automation_spec')} onSaved={saved} />
        </>
      )}
    </div>
  );
}
