import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ChangePreview } from '@amc/shared';
import { ChangePreviewPanel } from '../components/agency/ChangePreviewPanel';
import { isTextDeliverable, previewFailure, summarizePreview } from '../lib/agency/changePreview';
import { previewArtifactChange, reviseArtifact } from '../lib/api/projects';

const H = 'a'.repeat(64);
const noop = () => undefined;

function preview(overrides: Partial<ChangePreview> = {}): ChangePreview {
  return {
    schema_version: 'amc-change-preview/v1',
    project_id: 'p1',
    subject_ref: { ref: 'core', version: 1, content_hash: H },
    proposed_change_digest: H,
    basis: { artifact_heads: [], edge_digest: H, approval_bindings: [], rights_bindings: [], evidence_bindings: [], basis_digest: H },
    subject_approval_will_stale: false,
    affected: [],
    preserved: [],
    unknown_edges: [],
    coverage: 'COMPLETE',
    blockers: [],
    digest_encoding: 'AMC-CANON-1',
    relation_types: ['hard', 'soft'],
    preview_hash: 'b'.repeat(64),
    ...overrides,
  };
}

const copy = { artifact_id: 'copy', version: 1, severity: 'invalidated' as const, via: 'dependency' as const, path: [], approval_will_stale: true, edit_request_will_open: true };
const review = { ...copy, artifact_id: 'ad', severity: 'review_required' as const, via: 'claim_join' as const, approval_will_stale: false, edit_request_will_open: false };

function render(state: Parameters<typeof ChangePreviewPanel>[0]['state']): string {
  return renderToStaticMarkup(<ChangePreviewPanel state={state} labels={{ core: 'brand-core', copy: 'hero-copy' }} onApply={noop} onRecompute={noop} onCancel={noop} />);
}

function respond(body: unknown, status = 200) {
  return vi.fn().mockResolvedValue(new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }));
}

afterEach(() => vi.unstubAllGlobals());

describe('summarizePreview', () => {
  it('splits affected artifacts by severity and counts side effects', () => {
    const s = summarizePreview(preview({ affected: [copy, review], subject_approval_will_stale: true }));
    expect(s.invalidated.map((a) => a.artifact_id)).toEqual(['copy']);
    expect(s.review.map((a) => a.artifact_id)).toEqual(['ad']);
    expect(s.editRequests).toBe(1);
    expect(s.approvalsToStale).toBe(2);
    expect(s.noDependents).toBe(false);
  });

  it('claims "no dependents" only when coverage is COMPLETE', () => {
    expect(summarizePreview(preview()).noDependents).toBe(true);
    const partial = preview({ coverage: 'PARTIAL', unknown_edges: [{ from_ref: 'core', to_ref: 'x', reason: 'CROSS_ENGAGEMENT' }] });
    expect(summarizePreview(partial).noDependents).toBe(false);
    expect(summarizePreview(partial).needsAcknowledgement).toBe(true);
  });
});

describe('previewFailure', () => {
  it('reads a denied artifact exactly like a missing one', () => {
    expect(previewFailure({ status: 403, message: 'forbidden' })).toEqual({ kind: 'not_found' });
    expect(previewFailure({ status: 404, message: 'missing' })).toEqual({ kind: 'not_found' });
  });

  it('tells a read-only member so, instead of calling the deliverable missing', () => {
    const err = Object.assign(new Error('Your role (viewer) is read-only, so nothing was changed'), { status: 403, code: 'ROLE_READ_ONLY' });
    const state = previewFailure(err);
    expect(state).toEqual({ kind: 'read_only', message: err.message });
    expect(render(state)).toContain('is read-only, so nothing was changed. Ask someone who can edit');
  });

  it('maps a 409 to a stale state that can be recomputed', () => {
    const err = Object.assign(new Error('STALE_BASIS: moved'), { status: 409 });
    expect(previewFailure(err)).toEqual({ kind: 'stale', message: 'STALE_BASIS: moved' });
  });

  it('keeps any other failure as an error', () => {
    expect(previewFailure(Object.assign(new Error('boom'), { status: 500 }))).toEqual({ kind: 'error', message: 'boom' });
  });
});

describe('isTextDeliverable', () => {
  it('allows text and structured text, refuses binaries', () => {
    expect(isTextDeliverable('text/markdown')).toBe(true);
    expect(isTextDeliverable('application/json')).toBe(true);
    expect(isTextDeliverable(null)).toBe(true);
    expect(isTextDeliverable('image/png')).toBe(false);
    expect(isTextDeliverable('application/pdf')).toBe(false);
  });
});

describe('ChangePreviewPanel', () => {
  it('renders nothing while idle', () => {
    expect(render({ kind: 'idle' })).toBe('');
  });

  it('marks the loading state busy', () => {
    const html = render({ kind: 'loading' });
    expect(html).toContain('aria-busy="true"');
  });

  it('lists affected artifacts by name with a text coverage badge', () => {
    const html = render({ kind: 'ready', preview: preview({ affected: [copy] }) });
    expect(html).toContain('Complete coverage');
    expect(html).toContain('hero-copy');
    expect(html).toContain('Apply revision');
    expect(html).not.toContain('No dependents.');
  });

  it('says "no dependents" for a complete preview with nothing affected', () => {
    expect(render({ kind: 'ready', preview: preview() })).toContain('No dependents.');
  });

  it('shows a partial banner listing unknown edges and gates apply on acknowledgement', () => {
    const partial = preview({ coverage: 'PARTIAL', unknown_edges: [{ from_ref: 'core', to_ref: 'far', reason: 'CROSS_ENGAGEMENT' }] });
    const html = render({ kind: 'ready', preview: partial });
    expect(html).toContain('Partial coverage');
    expect(html).toContain('role="alert"');
    expect(html).toContain('far: depends across another project');
    expect(html).not.toContain('No dependents.');
    expect(html).toMatch(/<button[^>]*disabled=""[^>]*>Apply revision/);
  });

  it('offers a recompute on a stale basis, in an alert', () => {
    const html = render({ kind: 'stale', message: 'STALE_BASIS: moved' });
    expect(html).toContain('role="alert"');
    expect(html).toContain('Recompute impact');
  });

  it('uses not-found wording for a denied artifact', () => {
    expect(render({ kind: 'not_found' })).toContain('was not found in this project');
  });
});

describe('change preview API callers', () => {
  it('parses the preview with the strict shared contract', async () => {
    const body = preview();
    vi.stubGlobal('fetch', respond({ preview: body }));
    const result = await previewArtifactChange('p1', 'core', 'voice: bold');
    expect(result.preview.preview_hash).toBe(body.preview_hash);
  });

  it('sends the version and preview hash, never the preview itself', async () => {
    const fetchMock = respond({
      artifact: { artifact_id: 'core' },
      changed_version_ref: 'core:v2',
      blast_radius: { changed_ref: 'core:v2', affected: [], remediation_requests: [], certificate: {} },
    });
    vi.stubGlobal('fetch', fetchMock);
    await reviseArtifact('p1', 'core', { expectedVersion: 1, contentText: 'voice: bold', expectedPreviewHash: H }).catch(() => undefined);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toMatch(/\/projects\/p1\/artifacts\/core\/revisions$/);
    expect(JSON.parse(String(init.body))).toEqual({ expected_version: 1, content_text: 'voice: bold', expected_preview_hash: H });
  });

  it('surfaces a stale basis as a 409', async () => {
    vi.stubGlobal('fetch', respond({ detail: 'STALE_BASIS: moved' }, 409));
    const err = await reviseArtifact('p1', 'core', { expectedVersion: 1, contentText: 'x', expectedPreviewHash: H }).catch((e: unknown) => e);
    expect(previewFailure(err)).toEqual({ kind: 'stale', message: 'STALE_BASIS: moved' });
  });
});
