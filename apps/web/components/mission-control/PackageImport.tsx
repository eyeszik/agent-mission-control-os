"use client";

import { useRef, useState, type ChangeEvent } from 'react';
import type { PackageImportReport, PackageInspection } from '@amc/shared';
import { importPackage, inspectPackage } from '../../lib/api/projects';
import { PACKAGE_PROFILES } from '../../lib/workspace/package-profiles';

type PackageFile = PackageInspection['files'][number];
interface Checked { file: File; plan: PackageInspection }

const BUTTON = 'px-2 py-1 rounded-md border border-zinc-700 text-zinc-200 hover:border-zinc-500 disabled:opacity-50';
const PROBLEM_TEXT: Record<string, string> = {
  HASH_MISMATCH: 'the file was changed after it was packed',
  MISSING: 'the package lists it, but it is not inside',
  NOT_IN_MANIFEST: 'it is inside, but the package does not list it',
  UNSAFE_PATH: 'its path is not safe',
  NOT_A_REGULAR_FILE: 'it is a link or special file',
  ENCRYPTED: 'it is password protected',
  UNSUPPORTED_COMPRESSION: 'it is compressed in a way this app does not read',
  DUPLICATE_PATH: 'two files use the same path',
  DECLARED_TWICE: 'the package lists it twice',
  DEPENDENCY_CYCLE: 'it depends on itself through other files',
  UNKNOWN_ARTIFACT_TYPE: 'this app does not know this type of work',
  SECRET_SUSPECTED: 'it may contain a secret',
};
const ACTION_TEXT: Record<PackageFile['action'], string> = {
  CREATE: 'will be added',
  ALREADY_HERE: 'already in this project',
  KEEP_LOCAL: 'brought in before and changed here since; your version stays',
};
/** What counts against a file from a package. The approval request says it in the same words (`package_import.NOTE_TEXT`). */
export const NOTE_TEXT: Record<string, string> = {
  OTHER_VERSION_HERE: 'another version of it is already here and stays',
  TYPE_MISMATCH: 'its content does not look like the type it states',
  UPSTREAM_CHANGED_HERE: 'it was made from an older version of a file you changed here',
  SENDER_REJECTED: 'a reviewer rejected it in the sender’s project',
  SENDER_OUT_OF_DATE: 'something it was made from had changed in the sender’s project',
  SENDER_ARCHIVED: 'it was archived in the sender’s project',
  SENDER_RIGHTS_EXPIRED: 'its usage rights had expired in the sender’s project',
  EARLIER_REJECTED: 'a reviewer rejected it in an earlier project',
  EARLIER_OUT_OF_DATE: 'something it was made from had changed in an earlier project',
  EARLIER_ARCHIVED: 'it was archived in an earlier project',
  EARLIER_RIGHTS_EXPIRED: 'its usage rights had expired in an earlier project',
};
/** Why a file was left out of a package or workspace copy. */
export const SKIPPED_TEXT: Record<string, string> = {
  SECRET_SUSPECTED: 'it may contain a secret',
  BYTES_DO_NOT_MATCH_HASH: 'the stored file is missing or damaged',
  NOT_IN_PROJECT_STORAGE: 'its file is not in project storage',
};

const plural = (count: number, noun: string): string => `${count} ${noun}${count === 1 ? '' : 's'}`;
const keptText = (count: number): string => `${plural(count, 'file')} you changed here ${count === 1 ? 'stays as it is' : 'stay as they are'}`;
export const countToAdd = (plan: PackageInspection): number => plan.files.filter((file) => file.action === 'CREATE').length;
export const countToWarn = (plan: PackageInspection): number => plan.files.filter((file) => file.new_warnings.length > 0).length;

/** What the one button does. It is only offered when there is something to do. */
export function describeWork(adding: number, warning: number): string {
  if (warning === 0) return `Add ${plural(adding, 'file')} to this project`;
  const warn = `new warnings to ${plural(warning, 'file')} already here`;
  return adding === 0 ? `Add ${warn}` : `Add ${plural(adding, 'file')}, and ${warn}`;
}

export function describeFile(file: PackageFile): string {
  return [
    ACTION_TEXT[file.action],
    ...file.notes.map((code) => NOTE_TEXT[code] ?? code),
    ...(file.missing_dependencies.length ? [`${plural(file.missing_dependencies.length, 'file')} it was made from ${file.missing_dependencies.length === 1 ? 'is' : 'are'} not in the package`] : []),
    ...(file.claimed_approval === 'approved' ? ['the sender says it was approved'] : []),
    ...(file.claimed_licenses.length ? [`the sender states this licence: ${file.claimed_licenses.join(', ')}`] : []),
  ].join('; ');
}

function describeWarned({ warned, requests_withdrawn }: PackageImportReport): string {
  if (warned.length === 0) return '';
  const asked = requests_withdrawn ? ` ${plural(requests_withdrawn, 'approval request')} did not show it and ${requests_withdrawn === 1 ? 'was' : 'were'} withdrawn: ask again.` : '';
  return ` ${plural(warned.length, 'file')} already here now ${warned.length === 1 ? 'carries' : 'carry'} a new warning. Decisions already made here stand, so look at ${warned.length === 1 ? 'it' : 'them'} again.${asked}`;
}

export function describeImport(report: PackageImportReport): string {
  const warned = describeWarned(report);
  const kept = report.kept_local ? ` ${keptText(report.kept_local)}.` : '';
  if (report.created.length === 0) return warned ? `No file was added.${kept}${warned}` : `Nothing was added${report.kept_local ? `: ${keptText(report.kept_local)}` : ''}.`;
  return `${plural(report.created.length, 'file')} added. None is approved here yet: record rights and ask for approval as usual.${kept}${warned}`;
}

function describeNothingToAdd(plan: PackageInspection): string {
  const kept = plan.files.filter((file) => file.action === 'KEEP_LOCAL').length;
  if (plan.files.length === 0) return 'There are no files in this package.';
  if (kept === 0) return 'Everything in this package is already here.';
  return `Nothing to add: ${keptText(kept)}${kept < plan.files.length ? ', and the rest is already here' : ''}.`;
}

function LeftOut({ files }: { files: PackageInspection['left_out'] }) {
  if (files.length === 0) return null;
  return (
    <div className="text-amber-300">
      <p>The sender’s project had {plural(files.length, 'file')} that {files.length === 1 ? 'is' : 'are'} not in this package:</p>
      <ul tabIndex={0} aria-label="Files left out" className="list-disc pl-4 max-h-48 overflow-auto">{files.map((f, i) => <li key={`${i}|${f.artifact_key}`} className="break-all">{f.artifact_key}: {SKIPPED_TEXT[f.reason] ?? f.reason}</li>)}</ul>
    </div>
  );
}

export function PackagePlan({ plan, busy, onImport, onCancel }: { plan: PackageInspection; busy: boolean; onImport: () => void; onCancel: () => void }) {
  const adding = countToAdd(plan);
  const warning = countToWarn(plan);
  const work = adding + warning > 0;
  return (
    <section aria-label="Package contents" className="flex flex-col gap-2 border border-zinc-800 rounded-md p-2">
      <p className="text-zinc-300">From “{plan.source_project}”, {plan.scope === 'approved' ? 'an approved package' : 'a working copy'} with {plural(plan.files.length, 'file')}{plan.profile === 'everything' ? '' : ` (${PACKAGE_PROFILES[plan.profile].label})`}.</p>
      {plan.context_files.length > 0 && <p className="text-zinc-400">It also carries {plural(plan.context_files.length, 'context page')} for people and AI tools. They summarise these files and are not brought in.</p>}
      <p className="text-zinc-400">The check shows whether files match the package’s own list. It can’t prove who made the package, so only bring in one from someone you trust.</p>
      {plan.problems.length > 0 && (
        <div role="alert" className="text-rose-300">
          <p>This package can’t be brought in:</p>
          <ul tabIndex={0} aria-label="Problems with this package" className="list-disc pl-4 max-h-48 overflow-auto">{plan.problems.map((p) => <li key={`${p.path}|${p.code}`} className="break-all">{p.path}: {PROBLEM_TEXT[p.code] ?? p.code}</li>)}</ul>
        </div>
      )}
      <LeftOut files={plan.left_out} />
      <ul tabIndex={0} aria-label="Files in the package" className="max-h-64 overflow-auto">
        {plan.files.map((file) => <li key={file.target_artifact_id} className="py-1 border-b border-zinc-800/40 last:border-0">
          <span className="font-mono break-all text-zinc-200">{file.path}</span> <span className="text-zinc-400">v{file.version}: {plan.importable ? describeFile(file) : 'not brought in'}</span>
        </li>)}
      </ul>
      <div className="flex gap-1.5">
        {plan.importable && work && <button type="button" className={BUTTON} disabled={busy} onClick={onImport}>{describeWork(adding, warning)}</button>}
        <button type="button" className={BUTTON} disabled={busy} onClick={onCancel}>Close</button>
      </div>
      {plan.importable && warning > 0 && <p className="text-amber-300">The sender now holds something against {plural(warning, 'file')} you brought in before. Adding the warning changes no file. Open approval requests for {warning === 1 ? 'it' : 'them'} are withdrawn, so whoever decides sees it.</p>}
      {plan.importable && !work && <p className="text-zinc-300">{describeNothingToAdd(plan)}</p>}
    </section>
  );
}

/** Check a package, show exactly what it would do, then do that. Mount with `key={projectId}`. */
export function PackageImport({ projectId, onImported }: { projectId: string; onImported: () => Promise<void> }) {
  const picker = useRef<HTMLInputElement>(null);
  const [checked, setChecked] = useState<Checked | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const run = async (work: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await work();
    } catch (err) {
      setChecked(null);
      setError(err instanceof Error ? err.message : 'That did not work');
    } finally {
      setBusy(false);
    }
  };
  const choose = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = ''; // choosing the same file again must check it again
    if (file) void run(async () => { setChecked(null); setChecked({ file, plan: await inspectPackage(projectId, file) }); });
  };
  const bringIn = ({ file, plan }: Checked) => run(async () => {
    const report = await importPackage(projectId, file, plan.plan_hash);
    setChecked(null);
    setMessage(describeImport(report));
    await onImported();
  });

  return (
    <div className="flex flex-col gap-2 text-xs">
      <div>
        <button type="button" className={BUTTON} disabled={busy} onClick={() => picker.current?.click()}>{busy ? 'Working…' : 'Bring in a package'}</button>
        <input ref={picker} type="file" accept=".zip,application/zip" aria-label="Package file" className="hidden" onChange={choose} />
      </div>
      {error && <p role="alert" className="text-rose-300">{error}</p>}
      {message && <p role="status" className="text-zinc-300">{message}</p>}
      {checked && <PackagePlan plan={checked.plan} busy={busy} onImport={() => void bringIn(checked)} onCancel={() => setChecked(null)} />}
    </div>
  );
}
