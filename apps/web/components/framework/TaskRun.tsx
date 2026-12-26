"use client";

import { useState } from 'react';
import type { AfRecipe, AfRecipeNotes, AfTaskDetail, ArtifactMetadataV2 } from '@amc/shared';
import { executeTask, listRecipes, saveRecipe } from '../../lib/api/agencyFramework';
import { listProjectArtifacts } from '../../lib/api/projects';
import { isPage, problemText, ranMessage, recipeLabel, recipeTone } from '../../lib/framework/recipes';
import { Badge, Button, ErrorNote, Field, RunnerOutput, inputClass, useLoad, useRunner } from '../agency/ui';

const refOf = (a: ArtifactMetadataV2) => `artifact:${a.artifact_id}@v${a.version}`;
const EMPTY: AfRecipeNotes = { title: '', problem: '', use_when: '', prerequisites: '', known_failures: '', reuse: 'THIS_PROJECT' };
const NOTE_FIELDS: { key: 'problem' | 'use_when' | 'prerequisites' | 'known_failures'; label: string; hint: string }[] = [
  { key: 'problem', label: 'Problem it solves', hint: 'What went wrong, or could go wrong, without it.' },
  { key: 'use_when', label: 'When to use it', hint: 'The kind of project it suits, and when not to use it.' },
  { key: 'prerequisites', label: 'What you need first', hint: 'Files or decisions that must exist.' },
  { key: 'known_failures', label: 'What went wrong and how to fix it', hint: 'So the next person does not find out again.' },
];

export function RecipeList({ recipes }: { recipes: AfRecipe[] }) {
  if (recipes.length === 0) return <p className="text-sm text-fg">No recipe for this task yet. Save one after its run has been verified, or bring in a package that has one.</p>;
  return (
    <ul className="flex flex-col gap-2" aria-label="Recipes for this task">
      {recipes.map((r) => (
        <li key={r.ref} className="flex flex-col gap-1 rounded-md border border-line p-3 text-sm text-fg">
          <span className="flex flex-wrap items-center gap-2">
            <span className="text-fg-strong">{r.recipe?.notes.title ?? 'Unreadable recipe'}</span>
            <Badge label={recipeLabel(r)} tone={recipeTone(r)} />
          </span>
          {!r.usable && <span>Not usable: {problemText(r)}.</span>}
          {r.recipe && (
            <details>
              <summary className="cursor-pointer text-fg-strong">Details</summary>
              <dl className="mt-2 flex flex-col gap-2 break-words">
                {NOTE_FIELDS.map((f) => r.recipe?.notes[f.key] ? <div key={f.key}><dt className="text-fg-strong">{f.label}</dt><dd className="whitespace-pre-wrap">{r.recipe.notes[f.key]}</dd></div> : null)}
                <div><dt className="text-fg-strong">What the check covers</dt><dd>{r.recipe.method.scope}</dd></div>
                <div><dt className="text-fg-strong">Proof</dt><dd>Verified {r.recipe.proof.verified_at.slice(0, 10)} in project {r.recipe.proof.project_id}. The check {r.recipe.report_passed ? 'found no problems' : 'found problems'} then.</dd></div>
              </dl>
            </details>
          )}
        </li>
      ))}
    </ul>
  );
}

function RunForm({ detail, recipes, act }: { detail: AfTaskDetail; recipes: AfRecipe[]; act: (label: string, fn: () => Promise<string>) => void }) {
  const { instance: t, local_method: method } = detail;
  const files = useLoad(() => listProjectArtifacts(t.project_id).then((r) => r.artifacts.filter(isPage)), [t.project_id]);
  const [chosen, setChosen] = useState<string[]>([]);
  const [recipe, setRecipe] = useState('');
  if (files.error) return <ErrorNote error={files.error} onRetry={files.reload} />;
  const refs = (files.data ?? []).map(refOf);
  const inputs = chosen.filter((c) => refs.includes(c));
  const picked = recipes.some((r) => r.usable && r.ref === recipe) ? recipe : '';
  const toggle = (ref: string) => setChosen(method?.single_input ? [ref] : inputs.includes(ref) ? inputs.filter((c) => c !== ref) : [...inputs, ref]);
  return (
    <div className="flex flex-col gap-3">
      <fieldset className="flex max-h-48 flex-col gap-1 overflow-y-auto rounded-md border border-line p-3">
        <legend className="px-1 text-sm font-medium text-fg-strong">{method?.single_input ? 'Page to check' : 'Pages to check together'}</legend>
        {files.data?.length === 0 && <p className="text-sm text-fg">This project has no page files yet.</p>}
        {files.data?.map((a) => (
          <label key={a.artifact_id} className="flex min-h-6 items-center gap-2 break-all text-sm text-fg-strong">
            <input type={method?.single_input ? 'radio' : 'checkbox'} name="afw-run-input" checked={inputs.includes(refOf(a))} onChange={() => toggle(refOf(a))} />
            {a.artifact_key} (version {a.version})
          </label>
        ))}
      </fieldset>
      <Field label="Follow a recipe" htmlFor="afw-run-recipe" hint="It is checked again before the run, and the report says what was different.">
        <select id="afw-run-recipe" className={inputClass} value={picked} onChange={(e) => setRecipe(e.target.value)}>
          <option value="">No recipe</option>
          {recipes.map((r) => r.usable ? <option key={r.ref} value={r.ref}>{r.recipe?.notes.title} ({recipeLabel(r).toLowerCase()})</option> : null)}
        </select>
      </Field>
      <div><Button disabled={inputs.length === 0 || inputs.length > 20} onClick={() => act('Run check', async () => ranMessage((await executeTask(t.plan_id, t.task_id, t.version, inputs, picked || null)).execution))}>Run check</Button></div>
    </div>
  );
}

function SaveForm({ detail, act }: { detail: AfTaskDetail; act: (label: string, fn: () => Promise<string>) => void }) {
  const [notes, setNotes] = useState(EMPTY);
  const { instance: t } = detail;
  const save = async () => {
    const saved = await saveRecipe(t.plan_id, t.task_id, t.version, notes);
    setNotes(EMPTY);
    return `Recipe saved (version ${saved.version}).`;
  };
  return (
    <details>
      <summary className="cursor-pointer text-sm font-medium text-fg-strong">Save this run as a recipe</summary>
      <div className="mt-3 flex flex-col gap-3">
        <Field label="Recipe name" htmlFor="afw-recipe-title">
          <input id="afw-recipe-title" className={inputClass} maxLength={120} value={notes.title} onChange={(e) => setNotes({ ...notes, title: e.target.value })} />
        </Field>
        {NOTE_FIELDS.map((f) => (
          <Field key={f.key} label={f.label} hint={f.hint} htmlFor={`afw-recipe-${f.key}`}>
            <textarea id={`afw-recipe-${f.key}`} rows={2} maxLength={2000} className={inputClass} value={notes[f.key]} onChange={(e) => setNotes({ ...notes, [f.key]: e.target.value })} />
          </Field>
        ))}
        <Field label="Where it may be used" htmlFor="afw-recipe-reuse" hint="A package can carry it to another project; this decides whether it can be run there.">
          <select id="afw-recipe-reuse" className={inputClass} value={notes.reuse} onChange={(e) => setNotes({ ...notes, reuse: e.target.value === 'ANY_PROJECT' ? 'ANY_PROJECT' : 'THIS_PROJECT' })}>
            <option value="THIS_PROJECT">This project only</option>
            <option value="ANY_PROJECT">Any project</option>
          </select>
        </Field>
        <div><Button disabled={notes.title.trim().length < 3 || notes.problem.trim().length < 3} onClick={() => act('Save recipe', save)}>Save recipe</Button></div>
      </div>
    </details>
  );
}

/** Run a task's own local check, and keep a verified run as a recipe. Mount with key={taskId}. */
export function TaskRun({ detail, onChanged }: { detail: AfTaskDetail; onChanged: () => void }) {
  const { instance: t, local_method: method } = detail;
  const runner = useRunner();
  const loaded = useLoad(() => listRecipes(t.project_id), [t.project_id]);
  if (!method) return null;
  // A recipe that can't be read names no task, so it is listed wherever recipes are.
  const recipes = (loaded.data ?? []).filter((r) => !r.recipe || r.recipe.task.task_id === t.task_id);
  const act = (label: string, fn: () => Promise<string>) => void runner.run(label, async () => {
    const said = await fn();
    loaded.reload();
    onChanged();
    return said;
  });
  return (
    <section aria-labelledby="afw-run-title" className="flex flex-col gap-3">
      <h4 id="afw-run-title" className="text-sm font-semibold text-fg-strong">Check and recipes</h4>
      <p className="text-sm text-fg">This check runs here and costs nothing. It covers {method.scope}.</p>
      <fieldset disabled={runner.busy} className="contents">
        {t.state === 'ACTIVE' ? <RunForm detail={detail} recipes={recipes} act={act} /> : null}
        {t.state === 'VERIFIED' || t.state === 'APPROVED' ? <SaveForm detail={detail} act={act} /> : null}
      </fieldset>
      <RunnerOutput message={runner.message} error={runner.error} />
      {loaded.error ? <ErrorNote error={loaded.error} onRetry={loaded.reload} /> : loaded.data ? <RecipeList recipes={recipes} /> : null}
    </section>
  );
}
