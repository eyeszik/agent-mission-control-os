import {
  AvicAdjustResponseSchema,
  AvicApprovalResponseSchema,
  AvicAssetListSchema,
  AvicAssetViewSchema,
  AvicCapabilitiesSchema,
  AvicComparisonSchema,
  AvicCompileResponseSchema,
  AvicConstructionResponseSchema,
  AvicEditResponseSchema,
  AvicNoteReviewResponseSchema,
  AvicNoteSchema,
  AvicNotesResponseSchema,
  AvicRecompileResponseSchema,
  AvicReconstructionSchema,
  AvicReleaseResponseSchema,
  type AvicAdjustResponse,
  type AvicApprovalResponse,
  type AvicAssetView,
  type AvicAxis,
  type AvicCapabilities,
  type AvicComparison,
  type AvicCompileResponse,
  type AvicConstruction,
  type AvicEditOp,
  type AvicEditResponse,
  type AvicNote,
  type AvicNoteRegion,
  type AvicNoteReviewResponse,
  type AvicNotesResponse,
  type AvicProofRef,
  type AvicRecompileResponse,
  type AvicReconstruction,
  type AvicReleaseResponse,
} from '@amc/shared';
import { apiFetch, apiFetchBlob } from './client';

// Visual compiler API (/avic). Responses are validated with the shared Zod twins. Writes carry an
// Idempotency-Key; an edit names the SVG it was made against, so a concurrent change is a 409, never
// an overwrite. Approval is decided in the approval queue; release is a local record with no effect.

const idem = () => (typeof crypto !== 'undefined' && 'randomUUID' in crypto ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`);
const enc = encodeURIComponent;
const assets = (projectId: string) => `/avic/projects/${enc(projectId)}/assets`;
const asset = (projectId: string, assetId: string) => `${assets(projectId)}/${enc(assetId)}`;

export const getAvicCapabilities = (): Promise<AvicCapabilities> =>
  apiFetch('/avic/capabilities', { method: 'GET' }, AvicCapabilitiesSchema);

export const listAssets = (projectId: string) =>
  apiFetch(assets(projectId), { method: 'GET' }, AvicAssetListSchema).then((r) => r.assets);

export const compileAsset = (projectId: string, requirement: unknown, styleProfile: string, seed: number): Promise<AvicCompileResponse> =>
  apiFetch(assets(projectId), {
    method: 'POST', idempotencyKey: idem(), body: JSON.stringify({ requirement, style_profile: styleProfile, seed }),
  }, AvicCompileResponseSchema);

export const getAsset = (projectId: string, assetId: string): Promise<AvicAssetView> =>
  apiFetch(asset(projectId, assetId), { method: 'GET' }, AvicAssetViewSchema);

export const fetchPreview = (projectId: string, assetId: string) => apiFetchBlob(`${asset(projectId, assetId)}/preview.png`);
export const fetchMasterSvg = (projectId: string, assetId: string) => apiFetchBlob(`${asset(projectId, assetId)}/master.svg`);

export const editAsset = (projectId: string, assetId: string, op: AvicEditOp, args: Record<string, unknown>,
  baseSvgSha256: string): Promise<AvicEditResponse> =>
  apiFetch(`${asset(projectId, assetId)}/edits`, {
    method: 'POST', idempotencyKey: idem(), body: JSON.stringify({ op, args, base_svg_sha256: baseSvgSha256 }),
  }, AvicEditResponseSchema);

export const recompileAsset = (projectId: string, assetId: string): Promise<AvicRecompileResponse> =>
  apiFetch(`${asset(projectId, assetId)}/recompile`, { method: 'POST', idempotencyKey: idem() }, AvicRecompileResponseSchema);

export const requestApproval = (projectId: string, assetId: string): Promise<AvicApprovalResponse> =>
  apiFetch(`${asset(projectId, assetId)}/approval`, { method: 'POST' }, AvicApprovalResponseSchema);

export const releaseLocal = (projectId: string, assetId: string, approvalId: string | null): Promise<AvicReleaseResponse> =>
  apiFetch(`${asset(projectId, assetId)}/release`, { method: 'POST', body: JSON.stringify({ approval_id: approvalId }) },
    AvicReleaseResponseSchema);

// Constructions: assets built from a recipe. A change is one parameter of the version that was opened.

export interface AvicChange { axis: AvicAxis; value: number; lockedAxes: AvicAxis[] }

export const getConstruction = (projectId: string, assetId: string): Promise<AvicConstruction | null> =>
  apiFetch(`${asset(projectId, assetId)}/construction`, { method: 'GET' }, AvicConstructionResponseSchema).then((r) => r.construction);

const compare = (projectId: string, assetId: string, body: Record<string, unknown>): Promise<AvicComparison> =>
  apiFetch(`${asset(projectId, assetId)}/compare`, { method: 'POST', body: JSON.stringify(body) }, AvicComparisonSchema);

export const compareConstructions = (projectId: string, assetId: string, otherAssetId: string) =>
  compare(projectId, assetId, { other_asset_id: otherAssetId });

export const previewChange = (projectId: string, assetId: string, change: AvicChange) =>
  compare(projectId, assetId, { axis: change.axis, value: change.value, locked_axes: change.lockedAxes });

export const adjustConstruction = (projectId: string, assetId: string, change: AvicChange, baseSvgSha256: string,
  saveAs: string | null): Promise<AvicAdjustResponse> =>
  apiFetch(`${asset(projectId, assetId)}/adjust`, {
    method: 'POST', idempotencyKey: idem(), body: JSON.stringify({
      axis: change.axis, value: change.value, locked_axes: change.lockedAxes, base_svg_sha256: baseSvgSha256, save_as: saveAs,
    }),
  }, AvicAdjustResponseSchema);

export const reconstructConstruction = (projectId: string, assetId: string): Promise<AvicReconstruction> =>
  apiFetch(`${asset(projectId, assetId)}/reconstruct`, { method: 'POST', idempotencyKey: idem() }, AvicReconstructionSchema);

export const fetchPackage = (projectId: string, assetId: string, include: string[]) =>
  apiFetchBlob(`${asset(projectId, assetId)}/package`, { include });

// Visual notes. The client names a version and a place; the server resolves every digest, the succession and the
// marked element, and decides who is answering.

const notes = (projectId: string, assetId: string) => `${asset(projectId, assetId)}/notes`;

export interface NoteDraft { criterion: string; elementId: string | null; region: AvicNoteRegion; viewing: NoteSize | null }
/** The size in the placement, in the units of its medium. */
export type NoteSize = { display_width_css_px: number } | { print_width_mm: number; viewing_distance_mm: number }
export interface NoteMark { elementId: string | null; region: AvicNoteRegion }

export const fetchProof = (projectId: string, proof: AvicProofRef) =>
  apiFetchBlob(`${asset(projectId, proof.asset_id)}/proofs/${proof.svg_version}/${proof.preview_version}/preview.png`);

export const getNotes = (projectId: string, assetId: string): Promise<AvicNotesResponse> =>
  apiFetch(notes(projectId, assetId), { method: 'GET' }, AvicNotesResponseSchema);

export const createNote = (projectId: string, proof: AvicProofRef, draft: NoteDraft): Promise<AvicNote> =>
  apiFetch(notes(projectId, proof.asset_id), {
    method: 'POST', idempotencyKey: idem(), body: JSON.stringify({
      svg_version: proof.svg_version, preview_version: proof.preview_version, criterion: draft.criterion, element_id: draft.elementId,
      region: draft.region, ...(draft.viewing ? { viewing: draft.viewing } : {}),
    }),
  }, AvicNoteSchema);

export const reviewNote = (projectId: string, note: AvicNote, candidate: AvicProofRef, mark: NoteMark | null, size: NoteSize | null): Promise<AvicNoteReviewResponse> =>
  apiFetch(`${notes(projectId, note.observed.asset_id)}/${note.note_id}/reviews`, {
    method: 'POST', idempotencyKey: idem(), body: JSON.stringify({
      candidate_asset_id: candidate.asset_id, svg_version: candidate.svg_version,
      ...(mark ? { element_id: mark.elementId, region: mark.region } : {}), ...(size ? { viewing: size } : {}),
    }),
  }, AvicNoteReviewResponseSchema);

export const askAiReviewer = (projectId: string, note: AvicNote, reviewId: string): Promise<AvicNoteReviewResponse> =>
  apiFetch(`${notes(projectId, note.observed.asset_id)}/${note.note_id}/reviews/${reviewId}/ai-verdict`,
    { method: 'POST', idempotencyKey: idem() }, AvicNoteReviewResponseSchema);
