"use client";

import { useState } from 'react';
import { saveDocument, type SeenDocument } from '../../../lib/api/research';
import { EMPTY_PLAN, PLAN_FIELDS, planText } from '../../../lib/agency/work';
import { Button, Card, Field, RunnerOutput, inputClass, useRunner } from '../ui';

/** Mount with key={projectId}: the text must never outlive the project it was typed for. */
export function AutomationPlanCard({ projectId, current, onSaved }: { projectId: string; current: SeenDocument | null; onSaved: () => void }) {
  const [plan, setPlan] = useState(EMPTY_PLAN);
  const runner = useRunner();
  const save = async (): Promise<string> => {
    const version = await saveDocument(projectId, 'automation_spec', planText(plan), current);
    setPlan(EMPTY_PLAN);
    onSaved();
    return `Automation plan saved (version ${version}). Nothing was started.`;
  };
  return (
    <Card id="automation-plan" title="Automation plan"
      description="What should run by itself, written down for review. Saving it starts nothing and sends nothing.">
      {current && <p className="text-sm text-fg">This project has a plan (version {current.version}). Saving writes the whole plan again as version {current.version + 1}.</p>}
      <div className="grid gap-4 lg:grid-cols-2">
        {PLAN_FIELDS.map((f) => (
          <Field key={f.key} label={f.label} hint={f.hint} htmlFor={`plan-${f.key}`}>
            <textarea id={`plan-${f.key}`} rows={3} maxLength={3000} value={plan[f.key]} className={inputClass}
              onChange={(e) => setPlan({ ...plan, [f.key]: e.target.value })} />
          </Field>
        ))}
      </div>
      <div><Button disabled={runner.busy || !plan.trigger.trim() || !plan.steps.trim()} onClick={() => runner.run('Save plan', save)}>Save plan</Button></div>
      <RunnerOutput message={runner.message} error={runner.error} />
    </Card>
  );
}
