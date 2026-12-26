import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { PackageImportReportSchema, PackageInspectionSchema, type PackageInspection } from '@amc/shared';
import { PackagePlan, describeFile, describeImport } from '../components/mission-control/PackageImport';
import { importPackage, inspectPackage } from '../lib/api/projects';

const fixture = JSON.parse(readFileSync(join(__dirname, '../../../packages/shared/tests/fixtures/project-os.json'), 'utf-8'));
const refused = PackageInspectionSchema.parse(fixture.PackageInspection);
const report = PackageImportReportSchema.parse(fixture.PackageImportReport);
const good: PackageInspection = { ...refused, importable: true, problems: [] };
const render = (plan: PackageInspection) => renderToStaticMarkup(<PackagePlan plan={plan} busy={false} onImport={() => undefined} onCancel={() => undefined} />);

afterEach(() => vi.unstubAllGlobals());

describe('package plan', () => {
  it('says why a package is refused and offers no way to add it', () => {
    const html = render(refused);
    expect(html).toContain('04_brand/mark.svg: the file was changed after it was packed');
    expect(html).not.toContain('to this project');
    expect(html).not.toContain('will be added');
  });

  it('shows what will be added and presents approval and licence as the sender’s words', () => {
    expect(render(good)).toContain('Add 1 file to this project');
    expect(render(good)).toContain('can’t prove who made the package');
    const text = describeFile(good.files[0]);
    expect(text).toContain('will be added; another version of it is already here and stays');
    expect(text).toContain('1 file it was made from is not in the package');
    expect(text).toContain('the sender says it was approved; the sender states this licence: owned by Acme');
  });

  it('lets the keyboard reach every list that scrolls', () => {
    const lists = render(refused).match(/<ul[^>]*overflow-auto[^>]*>/g) ?? [];
    expect(lists).toHaveLength(3); // problems, left out, files
    for (const list of lists) expect(list).toMatch(/tabindex="0".*aria-label="[^"]+"|aria-label="[^"]+".*tabindex="0"/i);
  });

  it('names the package type and says its context pages are not brought in', () => {
    expect(render(refused)).toContain('(Brand environment)');
    expect(render(refused)).toContain('2 context pages for people and AI tools. They summarise these files and are not brought in');
    expect(render({ ...good, profile: 'everything', context_files: [] })).not.toContain('context page');
  });

  it('offers nothing to add when everything is already here', () => {
    const html = render({ ...good, files: [{ ...good.files[0], action: 'ALREADY_HERE' }] });
    expect(html).toContain('Everything in this package is already here');
    expect(html).not.toContain('to this project');
    expect(describeImport({ ...report, created: [] })).toContain('Nothing was added');
    expect(describeImport(report)).toContain('1 file added. None is approved here yet');
  });
});

describe('package requests', () => {
  it('sends the file itself, and imports only the plan that was shown', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify(good), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify(report), { status: 201 }));
    vi.stubGlobal('fetch', fetchMock);
    const zip = new Blob(['zip']);
    const plan = await inspectPackage('p 1', zip);
    await importPackage('p 1', zip, plan.plan_hash);
    expect(fetchMock.mock.calls[0][0]).toContain('/projects/p%201/workspace/package/inspect');
    expect(fetchMock.mock.calls[1][0]).toContain(`/workspace/package/import?plan_hash=${plan.plan_hash}`);
    for (const [, init] of fetchMock.mock.calls) {
      expect(init.body).toBe(zip);
      expect(new Headers(init.headers).get('Content-Type')).toBe('application/zip');
    }
  });
});
