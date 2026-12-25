import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { PackageImportReport, PackageInspection } from '@amc/shared';
import { PackagePlan, describeFile, describeImport } from '../components/mission-control/PackageImport';

const fixture = JSON.parse(readFileSync(join(__dirname, '../../../packages/shared/tests/fixtures/project-os.json'), 'utf-8'));
const report = fixture.PackageImportReport as PackageImportReport;
const good = { ...fixture.PackageInspection, importable: true, problems: [], left_out: [] } as PackageInspection;
const render = (plan: PackageInspection) => renderToStaticMarkup(<PackagePlan plan={plan} busy={false} onImport={() => undefined} onCancel={() => undefined} />);

describe('what the plan must not hide or overstate', () => {
  const file = good.files[0];

  it('never says everything is here when a file was changed here or the package is empty', () => {
    const changed = render({ ...good, files: [{ ...file, action: 'KEEP_LOCAL', notes: [] }, { ...file, target_artifact_id: 'b', action: 'ALREADY_HERE' }] });
    expect(changed).not.toContain('Everything in this package is already here');
    expect(changed).toContain('Nothing to add: 1 file you changed here stays as it is, and the rest is already here.');
    const empty = render({ ...good, files: [] });
    expect(empty).not.toContain('Everything in this package is already here');
    expect(empty).toContain('There are no files in this package.');
    expect(describeImport({ ...report, created: [], kept_local: 1 })).not.toContain('everything in this package is already here');
    expect(describeImport({ ...report, kept_local: 1 })).toContain('1 file you changed here stays as it is.');
  });

  it('says what the sender knew against a file, and what it was made from', () => {
    const text = describeFile({ ...file, claimed_approval: 'rejected', notes: ['SENDER_REJECTED', 'SENDER_OUT_OF_DATE', 'SENDER_RIGHTS_EXPIRED', 'UPSTREAM_CHANGED_HERE'] });
    expect(text).toContain('a reviewer rejected it in the sender’s project');
    expect(text).toContain('something it was made from had changed in the sender’s project');
    expect(text).toContain('its usage rights had expired in the sender’s project');
    expect(text).toContain('it was made from an older version of a file you changed here');
    expect(text).not.toMatch(/SENDER_|UPSTREAM_/);
  });

  it('names files the sender left out', () => {
    const html = render({ ...good, left_out: [{ artifact_key: 'foundry-note', reason: 'SECRET_SUSPECTED' }] } as PackageInspection);
    expect(html).toContain('The sender’s project had 1 file that is not in this package');
    expect(html).toContain('foundry-note: it may contain a secret');
  });
});

describe('a warning that came later', () => {
  const file = { ...good.files[0], action: 'ALREADY_HERE' as const, notes: ['SENDER_REJECTED'], new_warnings: ['SENDER_REJECTED'] };

  it('can be added even when there is no file to add, and says what that does', () => {
    const html = render({ ...good, files: [file] });
    expect(html).toContain('already in this project; a reviewer rejected it in the sender’s project');
    expect(html).toContain('Add new warnings to 1 file already here');
    expect(html).toContain('Open approval requests for it are withdrawn');
    expect(html).not.toContain('Everything in this package is already here');
    expect(render({ ...good, files: [file, { ...good.files[0], target_artifact_id: 'b' }] })).toContain('Add 1 file, and new warnings to 1 file already here');
  });

  it('is not offered again once the file carries it', () => {
    const html = render({ ...good, files: [{ ...file, new_warnings: [] }] });
    expect(html).toContain('a reviewer rejected it in the sender’s project');
    expect(html).not.toContain('<button type="button" class="px-2 py-1 rounded-md border border-zinc-700 text-zinc-200 hover:border-zinc-500 disabled:opacity-50">Add');
  });

  it('reports the withdrawn request and leaves earlier decisions to a person', () => {
    const text = describeImport({ ...report, created: [], kept_local: 0, warned: ['a'], requests_withdrawn: 1 });
    expect(text).toBe('No file was added. 1 file already here now carries a new warning. Decisions already made here stand, so look at it again. 1 approval request did not show it and was withdrawn: ask again.');
    expect(describeImport({ ...report, warned: [], requests_withdrawn: 0 })).not.toContain('warning');
  });
});
