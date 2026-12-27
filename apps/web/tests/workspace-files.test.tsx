import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { BrandStartSchema, MaterializeReportSchema, WorkspaceArtifactSchema, type WorkspaceArtifact } from '@amc/shared';
import { WorkspaceFileList, WorkspaceFiles, canAskForApproval, canStartBrand, describeDelivery, describeDisk, describeReport, describeStart, previewKind } from '../components/mission-control/WorkspaceFiles';
import { downloadPackage, fetchArtifactFile, materializeWorkspace } from '../lib/api/projects';
import { packageFileName } from '../lib/workspace/package-profiles';
import { startBrandFromPackage } from '../lib/api/vnexus';

const fixture = JSON.parse(readFileSync(join(__dirname, '../../../packages/shared/tests/fixtures/project-os.json'), 'utf-8'));
const vnexus = JSON.parse(readFileSync(join(__dirname, '../../../packages/shared/tests/fixtures/vnexus.json'), 'utf-8'));
const blocked = WorkspaceArtifactSchema.parse(fixture.WorkspaceArtifact);
const report = MaterializeReportSchema.parse(fixture.MaterializeReport);
const ready: WorkspaceArtifact = { ...blocked, artifact_id: 'a2', approval: 'approved', rights: 'OK', disk_state: 'CURRENT', deliverable: true, blocked_by: [] };
const noop = () => undefined;

const render = (files: WorkspaceArtifact[]) =>
  renderToStaticMarkup(<WorkspaceFileList files={files} onPreview={noop} onDownload={noop} onApproval={noop} onRights={noop} onStartBrand={noop} />);

afterEach(() => vi.unstubAllGlobals());

describe('workspace files', () => {
  it('says why a file cannot be delivered, in plain words', () => {
    const html = render([blocked]);
    expect(html).toContain('04_brand/logo-mark.svg');
    expect(html).toContain('Not deliverable: no release approval for this version; no usage rights recorded');
    expect(html).toContain('the copy in the workspace is an older version');
  });

  it('marks approved work as ready without claiming it was sent', () => {
    expect(describeDelivery(ready)).toBe('Approved at version 2, ready to deliver');
    expect(describeDelivery({ ...blocked, blocked_by: ['SOMETHING_NEW'] })).toBe('Not deliverable: SOMETHING_NEW');
    expect(describeDisk('EDITED')).toContain('edited outside the app');
  });

  it('only previews types that cannot run code in the page', () => {
    expect(previewKind('image/svg+xml')).toBe('image');
    expect(previewKind('video/mp4')).toBe('video');
    expect(previewKind('text/html')).toBe('text');
    expect(previewKind('application/pdf')).toBeNull();
    expect(render([{ ...blocked, mime_type: 'application/pdf' }])).not.toContain('Preview');
  });

  it('offers the approval and rights steps only while they are missing', () => {
    expect(canAskForApproval(blocked)).toBe(true);
    expect(canAskForApproval({ ...blocked, approval: 'pending' })).toBe(false);
    expect(canAskForApproval({ ...blocked, status: 'invalidated' })).toBe(false);
    expect(render([blocked])).toContain('Record rights');
    expect(render([ready])).not.toContain('Record rights');
  });

  it('offers nothing that must fail for a file kept outside project storage', () => {
    const outside = { ...blocked, blocked_by: ['NOT_APPROVED', 'NOT_IN_PROJECT_STORAGE'] };
    expect(canAskForApproval(outside)).toBe(false);
    const html = render([outside]);
    expect(html).toContain('its file is not in project storage');
    expect(html).not.toContain('<button');
  });

  it('reports what was written, kept and left out', () => {
    const text = describeReport(report);
    expect(text).toContain('2 written, 1 already current');
    expect(text).toContain('An edited copy kept in 21_archive/edited-aaaaaaaaaaaa-logo-mark.svg');
    expect(text).toContain('foundry-note was left out: it may contain a secret');
  });
});

describe('a brand brought in from another project', () => {
  const brand: WorkspaceArtifact = { ...blocked, subtype: 'imported.vnexus_genome', path: '04_brand/brand-acme.json', approval: 'none', status: 'draft', blocked_by: ['NOT_APPROVED'] };
  const started = BrandStartSchema.parse(vnexus.brand_start);

  it('is started as a brand, not released as a file', () => {
    const html = render([brand]);
    expect(html).toContain('Start a brand from this file');
    expect(html).toContain('Its approval there does not count here');
    expect(html).not.toContain('Ask for approval');
    expect(render([blocked])).not.toContain('Start a brand');
  });

  it('is not offered while its logo file changed here', () => {
    expect(canStartBrand({ ...brand, status: 'review_required' })).toBe(false);
    expect(render([{ ...brand, status: 'review_required' }])).not.toContain('Start a brand from this file');
  });

  it('can be packed by a project that holds no files of its own', () => {
    const html = renderToStaticMarkup(<WorkspaceFiles projectId="p1" files={[]} onChanged={async () => undefined} />);
    for (const label of ['Download approved package', 'Download working copy']) {
      expect(html).toMatch(new RegExp(`<button type="button" class="[^"]*">${label}`)); // no disabled attribute
    }
  });

  it('says which version was used and what happens next', () => {
    expect(describeStart(started)).toMatch(/^Started .+ from version \d+ of project .+\. It is a draft: check it in VNEXUS Studio/);
    const approved = { ...started, created: false, version: { ...started.version, status: 'APPROVED' as const } };
    expect(describeStart(approved)).toMatch(/^Already started .+ It is approved here and in use\.$/);
  });

  it('names the project and the file, and checks the answer', async () => {
    const fetchMock = vi.fn().mockImplementation(async () => new Response(JSON.stringify(vnexus.brand_start), { status: 201 }));
    vi.stubGlobal('fetch', fetchMock);
    expect((await startBrandFromPackage('p1', 'a1')).brand.brand_id).toBe(started.brand.brand_id);
    expect(fetchMock.mock.calls[0][1]).toMatchObject({ method: 'POST', body: JSON.stringify({ project_id: 'p1', artifact_id: 'a1' }) });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('{"brand":{}}', { status: 201 })));
    await expect(startBrandFromPackage('p1', 'a1')).rejects.toThrow();
  });
});

describe('workspace requests', () => {
  it('asks for a package by scope and reads one file as a download', async () => {
    const fetchMock = vi.fn().mockImplementation(async () => new Response('zip', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    await downloadPackage('p 1', 'approved');
    expect(fetchMock.mock.calls[0][0]).toContain('/projects/p%201/workspace/package');
    expect(fetchMock.mock.calls[0][1]).toMatchObject({ method: 'POST', body: JSON.stringify({ scope: 'approved', profile: 'everything' }) });
    expect(new Headers(fetchMock.mock.calls[0][1].headers).get('Content-Type')).toBe('application/json');
    await downloadPackage('p 1', 'working', 'brand_reuse');
    expect(fetchMock.mock.calls[1][1]).toMatchObject({ body: JSON.stringify({ scope: 'working', profile: 'brand_reuse' }) });
    expect(packageFileName('working', 'brand_reuse')).toBe('project-working-brand_reuse.zip');
    await fetchArtifactFile('p1', 'a1', true);
    expect(fetchMock.mock.calls[2][0]).toContain('/projects/p1/artifacts/a1/content?download=true');
  });

  it('rejects a report that does not match the contract', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('{"written":"2"}', { status: 200 })));
    await expect(materializeWorkspace('p1')).rejects.toThrow();
  });
});
