import type { ChangePreview } from '@amc/shared';

// Pure view-model for the C02 change preview (WP04). The component renders
// what this returns; nothing here talks to the network.

export type PreviewState =
  | { kind: 'idle' }
  | { kind: 'loading' }
  | { kind: 'ready'; preview: ChangePreview }
  | { kind: 'stale'; message: string }
  | { kind: 'not_found' }
  | { kind: 'read_only'; message: string }
  | { kind: 'error'; message: string };

export interface PreviewSummary {
  invalidated: ChangePreview['affected'];
  review: ChangePreview['affected'];
  preserved: ChangePreview['preserved'];
  unknown: ChangePreview['unknown_edges'];
  /** True only when coverage is COMPLETE and nothing is affected: PARTIAL never claims "no dependents". */
  noDependents: boolean;
  editRequests: number;
  approvalsToStale: number;
  /** PARTIAL/UNKNOWN coverage: the reviewer must acknowledge the unknown impact before applying. */
  needsAcknowledgement: boolean;
}

export function summarizePreview(preview: ChangePreview): PreviewSummary {
  const affected = preview.affected;
  const approvals = affected.filter((a) => a.approval_will_stale).length + (preview.subject_approval_will_stale ? 1 : 0);
  return {
    invalidated: affected.filter((a) => a.severity === 'invalidated'),
    review: affected.filter((a) => a.severity === 'review_required'),
    preserved: preview.preserved,
    unknown: preview.unknown_edges,
    noDependents: preview.coverage === 'COMPLETE' && affected.length === 0,
    editRequests: affected.filter((a) => a.edit_request_will_open).length,
    approvalsToStale: approvals,
    needsAcknowledgement: preview.coverage !== 'COMPLETE',
  };
}

const TEXT_MIME = /^(text\/|application\/(json|xml|ld\+json|x-yaml|yaml)\b)/;

/** Only text deliverables can be edited in place; a missing mime type is treated as plain text, as the backend does. */
export function isTextDeliverable(mimeType: string | null | undefined): boolean {
  return !mimeType || TEXT_MIME.test(mimeType);
}

const UNKNOWN_REASON: Record<ChangePreview['unknown_edges'][number]['reason'], string> = {
  CROSS_ENGAGEMENT: 'depends across another project',
  TRUNCATED: 'beyond the preview depth limit',
  UNREADABLE: 'could not be read',
  UNMODELED_RELATION: 'linked by a relation the preview does not model',
};

export function unknownReason(reason: ChangePreview['unknown_edges'][number]['reason']): string {
  return UNKNOWN_REASON[reason];
}

function statusOf(err: unknown): number | null {
  if (typeof err === 'object' && err !== null && 'status' in err && typeof err.status === 'number') return err.status;
  return null;
}

function messageOf(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

/** The member may see the deliverable but not change it, so "not found" would be untrue. */
function isReadOnlyRole(err: unknown): boolean {
  return typeof err === 'object' && err !== null && 'code' in err && err.code === 'ROLE_READ_ONLY';
}

/** Map a preview/apply failure to a panel state. Any other denied artifact reads exactly like a missing one. */
export function previewFailure(err: unknown): PreviewState {
  const status = statusOf(err);
  if (isReadOnlyRole(err)) return { kind: 'read_only', message: messageOf(err) };
  if (status === 403 || status === 404) return { kind: 'not_found' };
  if (status === 409) return { kind: 'stale', message: messageOf(err) };
  return { kind: 'error', message: messageOf(err) };
}
