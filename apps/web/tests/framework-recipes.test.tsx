import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { AfExecutionReceiptSchema, AfRecipeSchema, type ArtifactMetadataV2 } from '@amc/shared';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { RecipeList } from '../components/framework/TaskRun';
import { executeTask } from '../lib/api/agencyFramework';
import { isPage, ranMessage, recipeLabel } from '../lib/framework/recipes';

const fixture = JSON.parse(readFileSync(join(__dirname, '..', '..', '..', 'packages', 'shared', 'tests', 'fixtures', 'agency-framework.json'), 'utf-8'));
const recipe = AfRecipeSchema.parse(fixture.recipe);
const receipt = AfExecutionReceiptSchema.parse(fixture.task_execution.execution);

afterEach(() => vi.unstubAllGlobals());

describe('recipes on a framework task', () => {
  it('never calls a recipe from another project proven here', () => {
    expect(recipeLabel(recipe)).toBe('Proven here');
    expect(recipeLabel({ ...recipe, proven_here: false, from_package: true })).toBe('Proven in another project');
  });

  it('says in words why a recipe cannot be used', () => {
    const html = renderToStaticMarkup(<RecipeList recipes={[{ ...recipe, usable: false, proven_here: false, problems: ['METHOD_CHANGED'] }]} />);
    expect(html).toContain('the check it uses works differently now');
    expect(html).not.toContain('METHOD_CHANGED');
    const unreadable = renderToStaticMarkup(<RecipeList recipes={[{ ...recipe, usable: false, proven_here: false, problems: ['UNREADABLE'], recipe: null }]} />);
    expect(unreadable).toContain('Unreadable recipe');
  });

  it('reports what a finished check found, what differed, and that nobody has verified it', () => {
    const used = { ref: recipe.ref, title: 't', source_project_id: 'p', proven_here: false, differences: [{ what: 'inputs', recipe: 'a', here: 'b' }] };
    const said = ranMessage({ ...receipt, report_passed: false, recipe: used });
    expect(said).toContain('It found problems');
    expect(said).toContain('files read: b (recipe: a)');
    expect(said).toContain('A second person still has to verify it');
    expect(ranMessage({ ...receipt, recipe: null })).not.toContain('recipe');
  });

  it('offers pages to check, not pictures or data files', () => {
    const file = (mime_type: string | null) => ({ mime_type }) as ArtifactMetadataV2;
    expect([null, 'text/html', 'text/html; charset=utf-8', 'text/plain'].map((m) => isPage(file(m)))).toEqual([true, true, true, true]);
    expect(['image/png', 'application/json', 'text/css'].map((m) => isPage(file(m)))).toEqual([false, false, false]);
  });

  it('sends the version and recipe the person saw', async () => {
    const sent: unknown[] = [];
    vi.stubGlobal('fetch', async (_url: string, init: RequestInit) => {
      sent.push(JSON.parse(String(init.body)));
      return new Response(JSON.stringify(fixture.task_execution), { status: 200, headers: { 'Content-Type': 'application/json' } });
    });
    await executeTask('plan', 'AGM-11-004', 3, ['artifact:a@v1'], recipe.ref);
    expect(sent).toEqual([{ expected_version: 3, input_refs: ['artifact:a@v1'], recipe_ref: recipe.ref }]);
  });
});
