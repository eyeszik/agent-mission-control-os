"use client";

import { useEffect, useMemo, useState } from 'react';
import type { MaterializeReport, WorkspaceArtifact } from '@amc/shared';
import { NOTE_TEXT, PackageImport, SKIPPED_TEXT } from './PackageImport';
import { requestFoundryApproval } from '../../lib/api/foundry';
import { downloadPackage, fetchArtifactFile, materializeWorkspace, recordArtifactRights } from '../../lib/api/projects';

const MEDIA_FILTERS = ['', 'image', 'video', 'audio', 'text', 'application'] as const;
const PREVIEW_TEXT_LIMIT = 20_000;
const BUTTON = 'px-2 py-1 rounded-md border border-zinc-700 text-zinc-200 hover:border-zinc-500 disabled:opacity-50';

const BLOCKED_TEXT: Record<string, string> = {
  NOT_APPROVED: 'no release approval for this version',
  REJECTED: 'a reviewer rejected this version',
  RIGHTS_MISSING: 'no usage rights recorded',
  RIGHTS_EXPIRED: 'its usage rights have expired',
  INVALIDATED: 'something it was made from has changed',
  REVIEW_REQUIRED: 'it needs another review',
  ARCHIVED: 'it is archived',
  NOT_IN_PROJECT_STORAGE: 'its file is not in project storage',
};
const DISK_TEXT: Record<WorkspaceArtifact['disk_state'], string> = {
  NOT_WRITTEN: 'not written to the workspace yet',
  CURRENT: 'the copy in the workspace is current',
  OUT_OF_DATE: 'the copy in the workspace is an older version',
  EDITED: 'the copy in the workspace was edited outside the app; writing files keeps that copy in the archive',
  UNSAFE_PATH: 'its workspace folder points outside the project, so nothing is written there',
};

export type PreviewKind = 'image' | 'video' | 'text';
interface Preview { name: string; kind: PreviewKind; url: string; text: string }

/** Pages, scripts and PDFs are shown as source or only downloaded: a stored file never runs inside this app. */
export function previewKind(mime: string): PreviewKind | null {
  if (mime.startsWith('image/')) return 'image';
  if (mime.startsWith('video/')) return 'video';
  return mime.startsWith('text/') || mime === 'application/json' ? 'text' : null;
}

export const describeDisk = (state: WorkspaceArtifact['disk_state']): string => DISK_TEXT[state];

export function describeDelivery(file: WorkspaceArtifact): string {
  if (file.deliverable) return `Approved at version ${file.version}, ready to deliver`;
  return `Not deliverable: ${file.blocked_by.map((code) => BLOCKED_TEXT[code] ?? code).join('; ')}`;
}

export const describeImportNotes = (notes: string[]): string => `Package check: ${notes.map((code) => NOTE_TEXT[code] ?? code).join('; ')}`;

const isStored = (file: WorkspaceArtifact): boolean => !file.blocked_by.includes('NOT_IN_PROJECT_STORAGE');

export const canAskForApproval = (file: WorkspaceArtifact): boolean =>
  file.approval === 'none' && isStored(file) && !['invalidated', 'review_required', 'archived'].includes(file.status);

export function describeReport(report: MaterializeReport): string {
  return [
    `${report.written} written, ${report.unchanged} already current${report.removed ? `, ${report.removed} old copies removed` : ''}.`,
    ...report.edits_kept.map((path) => `An edited copy kept in ${path}.`),
    ...report.skipped.map((s) => `${s.artifact_key} was left out: ${SKIPPED_TEXT[s.reason] ?? s.reason}.`),
  ].join(' ');
}

const needsRights = (file: WorkspaceArtifact): boolean => file.blocked_by.some((code) => code.startsWith('RIGHTS_'));
const baseName = (path: string): string => path.slice(path.lastIndexOf('/') + 1);

function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function RightsForm({ file, onRights }: { file: WorkspaceArtifact; onRights: (file: WorkspaceArtifact, license: string) => void }) {
  const [license, setLicense] = useState('');
  return (
    <details>
      <summary className="cursor-pointer text-zinc-300">Record rights</summary>
      <form className="flex gap-2 mt-1" onSubmit={(event) => { event.preventDefault(); if (license.trim()) onRights(file, license.trim()); }}>
        <input aria-label={`Licence for ${file.path}`} value={license} onChange={(event) => setLicense(event.target.value)} maxLength={200}
          placeholder="Who owns it, or the licence" className="flex-1 min-w-0 bg-zinc-950 border border-zinc-800 rounded-md px-2 py-1 text-zinc-100" />
        <button type="submit" disabled={!license.trim()} className={BUTTON}>Save</button>
      </form>
    </details>
  );
}

interface RowActions {
  onPreview: (file: WorkspaceArtifact) => void;
  onDownload: (file: WorkspaceArtifact) => void;
  onApproval: (file: WorkspaceArtifact) => void;
  onRights: (file: WorkspaceArtifact, license: string) => void;
}

function FileRow({ file, onPreview, onDownload, onApproval, onRights }: { file: WorkspaceArtifact } & RowActions) {
  return (
    <li className="flex flex-col gap-1 text-xs py-2 border-b border-zinc-800/40 last:border-0">
      <div className="flex items-baseline justify-between gap-2">
        <span className="break-all text-zinc-200 font-mono" title={file.artifact_id}>{file.path}</span>
        <span className="shrink-0 text-zinc-500 font-mono">v{file.version}</span>
      </div>
      <p className={file.deliverable ? 'text-emerald-300' : 'text-zinc-400'}>{describeDelivery(file)}</p>
      {file.import_notes.length > 0 && <p className="text-amber-300">{describeImportNotes(file.import_notes)}</p>}
      {file.disk_state !== 'CURRENT' && <p className="text-zinc-500">Workspace: {describeDisk(file.disk_state)}</p>}
      <div className="flex flex-wrap gap-1.5">
        {isStored(file) && previewKind(file.mime_type) && <button type="button" className={BUTTON} aria-label={`Preview ${file.path}`} onClick={() => onPreview(file)}>Preview</button>}
        {isStored(file) && <button type="button" className={BUTTON} aria-label={`Download ${file.path}`} onClick={() => onDownload(file)}>Download</button>}
        {canAskForApproval(file) && <button type="button" className={BUTTON} aria-label={`Ask for approval of ${file.path}`} onClick={() => onApproval(file)}>Ask for approval</button>}
      </div>
      {isStored(file) && needsRights(file) && <RightsForm file={file} onRights={onRights} />}
    </li>
  );
}

export function WorkspaceFileList({ files, ...actions }: { files: WorkspaceArtifact[] } & RowActions) {
  if (files.length === 0) return <p className="text-xs text-zinc-600">No files match.</p>;
  return <ul className="overflow-auto max-h-96">{files.map((file) => <FileRow key={file.artifact_id} file={file} {...actions} />)}</ul>;
}

function PreviewPane({ preview, onClose }: { preview: Preview; onClose: () => void }) {
  return (
    <figure className="border border-zinc-800 rounded-md p-2 flex flex-col gap-2">
      <figcaption className="flex items-center justify-between gap-2 text-xs text-zinc-400">
        <span className="break-all font-mono">{preview.name}</span>
        <button type="button" className={BUTTON} onClick={onClose}>Close preview</button>
      </figcaption>
      {/* eslint-disable-next-line @next/next/no-img-element -- a private blob, not an optimizable asset */}
      {preview.kind === 'image' && <img src={preview.url} alt={`Preview of ${preview.name}`} className="max-h-80 object-contain bg-white rounded-sm" />}
      {preview.kind === 'video' && <video src={preview.url} controls className="max-h-80" />}
      {preview.kind === 'text' && <pre className="max-h-80 overflow-auto text-xs text-zinc-300 whitespace-pre-wrap">{preview.text}</pre>}
    </figure>
  );
}

async function loadPreview(projectId: string, file: WorkspaceArtifact, kind: PreviewKind): Promise<Preview> {
  const { blob } = await fetchArtifactFile(projectId, file.artifact_id);
  const text = kind === 'text' ? (await blob.text()).slice(0, PREVIEW_TEXT_LIMIT) : '';
  return { name: file.path, kind, text, url: kind === 'text' ? '' : URL.createObjectURL(blob) };
}

export function WorkspaceFiles({ projectId, files, onChanged }: { projectId: string; files: WorkspaceArtifact[]; onChanged: () => Promise<void> }) {
  const [media, setMedia] = useState<string>('');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const shown = useMemo(() => files.filter((file) => !media || file.mime_type.startsWith(`${media}/`)), [files, media]);
  const ready = useMemo(() => files.filter((file) => file.deliverable).length, [files]);

  useEffect(() => { setPreview(null); setMessage(null); setError(null); }, [projectId]);
  useEffect(() => () => { if (preview?.url) URL.revokeObjectURL(preview.url); }, [preview]);

  const run = async (work: () => Promise<string | null>) => {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      setMessage(await work());
    } catch (err) {
      setError(err instanceof Error ? err.message : 'That did not work');
    } finally {
      setBusy(false);
    }
  };
  const changing = (work: () => Promise<string>) => run(async () => { const done = await work(); await onChanged(); return done; });
  const save = (scope: 'approved' | 'working') => run(async () => {
    saveBlob((await downloadPackage(projectId, scope)).blob, `project-${scope}.zip`);
    return scope === 'approved' ? 'Package downloaded. Nothing was published or sent.' : 'Working copy downloaded. It is not a delivery.';
  });
  const actions: RowActions = {
    onPreview: (file) => void run(async () => { const kind = previewKind(file.mime_type); if (kind) setPreview(await loadPreview(projectId, file, kind)); return null; }),
    onDownload: (file) => void run(async () => { saveBlob((await fetchArtifactFile(projectId, file.artifact_id, true)).blob, baseName(file.path)); return null; }),
    onApproval: (file) => void changing(async () => {
      // The approval is bound to this version's exact bytes; the id only has to be stable per file and version.
      await requestFoundryApproval(projectId, file.artifact_id, `ws-v${file.version}-${file.artifact_id.slice(-80)}`);
      return `Approval requested for ${file.path}. Someone else has to decide it under Approvals.`;
    }),
    onRights: (file, license) => void changing(async () => { await recordArtifactRights(projectId, file.artifact_id, license); return `Rights recorded for ${file.path}.`; }),
  };

  return (
    <div className="flex flex-col gap-2 min-h-0">
      <div className="flex items-center justify-between">
        <p className="text-xs text-zinc-500">Files ({ready} of {files.length} ready to deliver)</p>
        <label className="text-xs text-zinc-500 flex items-center gap-1">
          Type
          <select value={media} onChange={(event) => setMedia(event.target.value)} className="bg-zinc-950 border border-zinc-800 rounded-sm px-1 text-zinc-200">
            {MEDIA_FILTERS.map((value) => <option key={value} value={value}>{value === 'application' ? 'data' : value || 'all'}</option>)}
          </select>
        </label>
      </div>
      <div className="flex flex-wrap gap-1.5 text-xs">
        <button type="button" className={BUTTON} disabled={busy || files.length === 0} onClick={() => void changing(async () => describeReport(await materializeWorkspace(projectId)))}>Write files to workspace</button>
        <button type="button" className={BUTTON} disabled={busy || ready === 0} onClick={() => void save('approved')}>Download approved package</button>
        <button type="button" className={BUTTON} disabled={busy || files.length === 0} onClick={() => void save('working')}>Download working copy</button>
      </div>
      <PackageImport key={projectId} projectId={projectId} onImported={async () => { setMessage(null); await onChanged(); }} />
      {error && <p role="alert" className="text-xs text-rose-300">{error}</p>}
      {message && <p role="status" className="text-xs text-zinc-300">{message}</p>}
      {preview && <PreviewPane preview={preview} onClose={() => setPreview(null)} />}
      <WorkspaceFileList files={shown} {...actions} />
    </div>
  );
}
