import {
  ActionPreviewSchema,
  ActionViewSchema,
  AnalyticsSchema,
  AttentionItemSchema,
  AuthorityTwinSchema,
  AutonomyResponseSchema,
  BudgetEnvelopeSchema,
  DriftReportSchema,
  FreezeListSchema,
  LooseRecordSchema,
  CatalogSnapshotSchema,
  ClientSchema,
  DeliverableSchema,
  DeliveryManifestSchema,
  HandoverSchema,
  EvidenceSchema,
  LifecycleSchema,
  MemoryRecordSchema,
  WithdrawnFigureSchema,
  type MemoryRecord,
  MissionViewSchema,
  LiveEnablementSchema,
  MissionPreviewSchema,
  MissionSummarySchema,
  RecoveryItemSchema,
  SavedBriefSchema,
  UncertaintyDebtSchema,
  type ActionEvidence,
  type ActionPreview,
  type ActionView,
  type AgencyAnalytics,
  type AgencyClient,
  type AttentionItem,
  type AuthorityTwin,
  type AutonomyLevel,
  type CatalogSnapshot,
  type Deliverable,
  type DeliveryManifest,
  type Handover,
  type Lifecycle,
  type MissionView,
  type MissionPreview,
  type MissionSummary,
  type RecoveryItem,
  type SavedBrief,
  type WithdrawnFigure,
} from '@amc/shared';
import type { FigureDraft } from '../results/savedFigures';
import { apiFetch, type RuntimeSchema } from './client';

// Agency OS client (/agency-os and /actions). Every response is parsed with its
// Zod twin (packages/shared/src/schemas/agencyOs.ts), so a drifted backend fails
// here, at the boundary, instead of rendering something wrong.

export function newKey(): string {
  return typeof crypto !== 'undefined' && 'randomUUID' in crypto ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`;
}

const enc = encodeURIComponent;
interface Parser<T> { parse(input: unknown): T }
const isObject = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v);
/** Parse `{ [key]: T }` and return the inner value. */
function wrap<T>(key: string, inner: Parser<T>): RuntimeSchema<T> {
  return { parse(input: unknown): T { if (!isObject(input) || !(key in input)) throw new Error(`agency-os: response missing '${key}'`); return inner.parse(input[key]); } };
}
function list<T>(inner: Parser<T>): Parser<T[]> {
  return { parse(input: unknown): T[] { if (!Array.isArray(input)) throw new Error('agency-os: expected a list'); return input.map((x) => inner.parse(x)); } };
}
const R = LooseRecordSchema;
const post = (body: unknown, idempotencyKey?: string) => ({ method: 'POST', body: JSON.stringify(body), ...(idempotencyKey ? { idempotencyKey } : {}) });

// ---- catalogue and governance
export const getCatalog = (): Promise<CatalogSnapshot> => apiFetch('/actions/catalog', { method: 'GET' }, CatalogSnapshotSchema);
export const getLive = () => apiFetch('/actions/live', { method: 'GET' }, LiveEnablementSchema);
export const getDrift = () => apiFetch('/actions/drift', { method: 'GET' }, DriftReportSchema);
export const getBudget = () => apiFetch('/actions/budget', { method: 'GET' }, BudgetEnvelopeSchema);
export const simulateBudget = (body: { scope_kind: string; scope_ref: string; currency: string; ceiling_minor: number }) =>
  apiFetch('/actions/budget/simulate', post(body), R);
export const getFreezes = () => apiFetch('/actions/freezes', { method: 'GET' }, FreezeListSchema);
export const getUncertainty = () => apiFetch('/actions/uncertainty', { method: 'GET' }, UncertaintyDebtSchema);
export const createFreeze = (body: { scope_kind: 'TENANT' | 'PROJECT'; scope_ref?: string; reason: string }) =>
  apiFetch('/actions/freezes', post(body), wrap('freeze', R));
export const liftFreeze = (freezeId: string, reason: string) =>
  apiFetch(`/actions/freezes/${enc(freezeId)}/lift`, post({ reason }), wrap('freeze', R));
const AutonomyResponse = AutonomyResponseSchema;
export const getAutonomy = (projectId: string) => apiFetch(`/actions/projects/${enc(projectId)}/autonomy`, { method: 'GET' }, AutonomyResponse);
export const setAutonomy = (projectId: string, autonomy: AutonomyLevel) =>
  apiFetch(`/actions/projects/${enc(projectId)}/autonomy`, { method: 'PUT', body: JSON.stringify({ autonomy }) }, AutonomyResponse);

// ---- governed actions
export interface ProposalInput {
  capability_id: string;
  project_id: string;
  environment: 'LOCAL' | 'SANDBOX' | 'LIVE';
  args: Record<string, unknown>;
  dependency_refs?: string[];
  ttl_seconds?: number;
}
export const previewAction = (body: ProposalInput): Promise<ActionPreview> => apiFetch('/actions/preview', post(body), ActionPreviewSchema);
export const proposeAction = (body: ProposalInput, idempotencyKey: string): Promise<ActionView> =>
  apiFetch('/actions', post(body, idempotencyKey), wrap('action', ActionViewSchema));
export const listActions = (projectId?: string): Promise<ActionView[]> =>
  apiFetch(`/actions${projectId ? `?project_id=${enc(projectId)}` : ''}`, { method: 'GET' }, wrap('actions', list(ActionViewSchema)));
export const getAction = (id: string): Promise<ActionView> => apiFetch(`/actions/${enc(id)}`, { method: 'GET' }, wrap('action', ActionViewSchema));
export const getEvidence = (id: string): Promise<ActionEvidence> => apiFetch(`/actions/${enc(id)}/evidence`, { method: 'GET' }, EvidenceSchema);
const actionOp = (id: string, op: string, body: unknown = {}) => apiFetch(`/actions/${enc(id)}/${op}`, post(body), wrap('action', ActionViewSchema));
export const dispatchAction = (id: string) => actionOp(id, 'dispatch');
export const cancelAction = (id: string, reason: string) => actionOp(id, 'cancel', { reason });
export const reconcileAction = (id: string) => actionOp(id, 'reconcile');
export const retryAction = (id: string) => actionOp(id, 'retry');
export const getRecovery = (): Promise<RecoveryItem[]> => apiFetch('/actions/recovery', { method: 'GET' }, wrap('items', list(RecoveryItemSchema)));

// ---- agency OS
export const getMe = (): Promise<AuthorityTwin> => apiFetch('/agency-os/me', { method: 'GET' }, AuthorityTwinSchema);
export const listClients = (): Promise<AgencyClient[]> => apiFetch('/agency-os/clients', { method: 'GET' }, wrap('clients', list(ClientSchema)));
export const createClient = (display_name: string, notes = ''): Promise<AgencyClient> =>
  apiFetch('/agency-os/clients', post({ display_name, notes }), wrap('client', ClientSchema));
export const linkProject = (clientId: string, projectId: string) =>
  apiFetch(`/agency-os/clients/${enc(clientId)}/projects`, post({ project_id: projectId }), wrap('link', R));
export const getOffboarding = (clientId: string) =>
  apiFetch(`/agency-os/clients/${enc(clientId)}/offboarding`, { method: 'GET' }, R);
export const startOffboarding = (clientId: string) =>
  apiFetch(`/agency-os/clients/${enc(clientId)}/offboarding`, post({}), wrap('client', ClientSchema));
export const archiveClient = (clientId: string) => apiFetch(`/agency-os/clients/${enc(clientId)}/archive`, post({}), wrap('client', ClientSchema));
/** Makes a client active again. `fromStatus` and `seenAt` (its `updated_at`) are what the person saw, so it can't undo a later change. */
export const restoreClient = (clientId: string, fromStatus: 'OFFBOARDING' | 'ARCHIVED', seenAt: string) =>
  apiFetch(`/agency-os/clients/${enc(clientId)}/restore`, post({ from_status: fromStatus, seen_at: seenAt }), wrap('client', ClientSchema));

/** Facts the person states beside the brief; nothing is guessed from the text. */
export interface BriefDetails { business_name?: string; url?: string; description?: string; objectives?: string[]; constraints?: string[] }

export const saveBrief = (projectId: string, brief: string, details: BriefDetails, expectedVersion: number, idempotencyKey: string): Promise<SavedBrief> =>
  apiFetch(`/agency-os/projects/${enc(projectId)}/briefs`, post({ brief, details, expected_version: expectedVersion }, idempotencyKey), wrap('brief', SavedBriefSchema));
export const listBriefs = (projectId: string): Promise<SavedBrief[]> =>
  apiFetch(`/agency-os/projects/${enc(projectId)}/briefs`, { method: 'GET' }, wrap('briefs', list(SavedBriefSchema)));
export interface WorkLink { artifact_id: string; version: number; brief_version: number; linked: boolean }
/** Says that one file answers a brief, at exactly these versions, or takes that back. It approves nothing. */
export const linkBriefWork = (projectId: string, briefRef: string, link: WorkLink, idempotencyKey: string): Promise<SavedBrief> =>
  apiFetch(`/agency-os/projects/${enc(projectId)}/briefs/${enc(briefRef)}/work`, post(link, idempotencyKey), wrap('brief', SavedBriefSchema));
export const previewMission = (brief: string, projectId: string, details: BriefDetails = {}): Promise<MissionPreview> =>
  apiFetch('/agency-os/missions/preview', post({ brief, project_id: projectId, details }), MissionPreviewSchema);
export const launchMission = (brief: string, projectId: string, idempotencyKey: string): Promise<MissionSummary> =>
  apiFetch('/agency-os/missions', post({ brief, project_id: projectId }, idempotencyKey), wrap('mission', MissionSummarySchema));
export const listMissions = (projectId: string) =>
  apiFetch(`/agency-os/projects/${enc(projectId)}/missions`, { method: 'GET' }, wrap('missions', list(R)));
export const requestRevision = (projectId: string, artifactId: string, note: string) =>
  apiFetch(`/agency-os/projects/${enc(projectId)}/revisions`, post({ artifact_id: artifactId, note }), wrap('revision', R));
export const getLifecycle = (projectId: string): Promise<Lifecycle> =>
  apiFetch(`/agency-os/projects/${enc(projectId)}/lifecycle`, { method: 'GET' }, LifecycleSchema);
export const getMissionView = (projectId: string): Promise<MissionView> =>
  apiFetch(`/agency-os/projects/${enc(projectId)}/mission`, { method: 'GET' }, MissionViewSchema);
export const getDeliverables = (projectId: string): Promise<Deliverable[]> =>
  apiFetch(`/agency-os/projects/${enc(projectId)}/deliverables`, { method: 'GET' }, wrap('deliverables', list(DeliverableSchema)));
export const exportManifest = (projectId: string, artifactIds: string[]): Promise<DeliveryManifest> =>
  apiFetch(`/agency-os/projects/${enc(projectId)}/deliverables/export`, post({ artifact_ids: artifactIds }), wrap('manifest', DeliveryManifestSchema));
export interface HandoverInput { version: number; recipient: string; note: string }
/** Records that a person handed over exactly this version. It sends nothing. */
export const recordHandover = (projectId: string, artifactId: string, handover: HandoverInput, idempotencyKey: string): Promise<Handover> =>
  apiFetch(`/agency-os/projects/${enc(projectId)}/deliverables/${enc(artifactId)}/handovers`, post(handover, idempotencyKey), wrap('handover', HandoverSchema));
export const takeBackHandover = (projectId: string, handoverId: string): Promise<Handover> =>
  apiFetch(`/agency-os/projects/${enc(projectId)}/handovers/${enc(handoverId)}/take-back`, post({}), wrap('handover', HandoverSchema));
export const getAttention = (): Promise<AttentionItem[]> => apiFetch('/agency-os/attention', { method: 'GET' }, wrap('items', list(AttentionItemSchema)));
export const getAnalytics = (projectId?: string): Promise<AgencyAnalytics> =>
  apiFetch(`/agency-os/analytics${projectId ? `?project_id=${enc(projectId)}` : ''}`, { method: 'GET' }, AnalyticsSchema);

// ---- project foundation (existing Project OS routes)
export const createFoundationArtifact = (projectId: string, artifactType: string, text: string) =>
  apiFetch(`/projects/${enc(projectId)}/artifacts`, post({ artifact_key: artifactType, artifact_type: artifactType, content_text: text }, newKey()),
    R);
export const listMemory = (projectId: string, scope?: MemoryRecord['scope']): Promise<MemoryRecord[]> =>
  apiFetch(`/projects/${enc(projectId)}/memory${scope ? `?scope=${scope}` : ''}`, { method: 'GET' }, wrap('memory', list(MemoryRecordSchema)));
/** The server refuses a figure its cited measurements do not show. It answers QUARANTINED when a higher decision stands. */
export const saveFigure = (projectId: string, figure: FigureDraft): Promise<string> =>
  apiFetch(`/projects/${enc(projectId)}/memory`, post({
    scope: 'M5_PERFORMANCE', authority: 'VERIFIED_EVIDENCE', subject_key: figure.subjectKey,
    body: figure.body, source_refs: figure.sourceRefs, fresh_until: figure.goodUntil,
  }), wrap('status', { parse: (status: unknown) => String(status) }));
/** Newest first. A number saved again after that is still listed. */
export const listWithdrawnFigures = (projectId: string): Promise<WithdrawnFigure[]> =>
  apiFetch(`/projects/${enc(projectId)}/memory/withdrawals`, { method: 'GET' }, wrap('withdrawals', list(WithdrawnFigureSchema)));
/** Takes a saved figure out of use. The record and the reason stay in the project. */
export const withdrawFigure = (projectId: string, memoryId: string, reason: string): Promise<MemoryRecord> =>
  apiFetch(`/projects/${enc(projectId)}/memory/${enc(memoryId)}/withdraw`, post({ reason }), wrap('memory', MemoryRecordSchema));
/** A proposal changes nothing until someone else confirms that exact record. */
export const proposeBrand = (projectId: string, subjectKey: string, brandName: string, palette: Record<string, string>) =>
  apiFetch(`/projects/${enc(projectId)}/memory`, post({
    scope: 'M2_PROJECT', authority: 'WORKING_CONTEXT', subject_key: subjectKey,
    body: { brand_name: brandName, palette }, source_refs: ['art:brand_core:v1'],
  }), R);
export const confirmBrand = (projectId: string, memoryId: string) =>
  apiFetch(`/projects/${enc(projectId)}/memory/${enc(memoryId)}/promote`, post({ to_authority: 'BRAND_CANON' }), R);
