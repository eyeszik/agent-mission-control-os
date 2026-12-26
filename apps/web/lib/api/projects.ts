import {
  ArtifactRevisionResponseSchema,
  CalendarEntriesResponseSchema,
  CalendarViewSchema,
  ChangePreviewResponseSchema,
  ContentItemResponseSchema,
  ContentItemsResponseSchema,
  CreatedProjectResponseSchema,
  ImprovementResponseSchema,
  ImprovementsResponseSchema,
  MaterializeReportSchema,
  MeasurementsResponseSchema,
  MessageResponseSchema,
  MessagesResponseSchema,
  PackageImportReportSchema,
  PackageInspectionSchema,
  PortfolioSchema,
  ProjectArtifactsResponseSchema,
  ProjectDetailResponseSchema,
  ProjectEventsResponseSchema,
  ProjectListResponseSchema,
  PublicationsResponseSchema,
  PublishedPostResponseSchema,
  RecordedMeasurementSchema,
  ScheduledJobResponseSchema,
  ThreadResponseSchema,
  ThreadsResponseSchema,
  WorkspaceViewSchema,
  type ActivityType,
  type ImprovementCandidate,
  type PackageProfile,
  type PublishedPost,
  type ContentState,
} from '@amc/shared';
import { apiFetch, apiFetchBlob } from './client';

// Every project-OS response is validated against the shared contract
// (packages/shared/src/schemas/projectOs.ts), so backend/frontend drift fails
// at the boundary instead of rendering wrong.

function newKey(): string {
  return typeof crypto !== 'undefined' && 'randomUUID' in crypto ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`;
}

const project = (projectId: string) => `/projects/${encodeURIComponent(projectId)}`;

export const listProjects = () => apiFetch('/projects', { method: 'GET' }, ProjectListResponseSchema);

export const getProject = (projectId: string) => apiFetch(project(projectId), { method: 'GET' }, ProjectDetailResponseSchema);

export function createProject(input: { display_name: string; description?: string; brand_name?: string }) {
  return apiFetch('/projects', { method: 'POST', body: JSON.stringify(input), idempotencyKey: newKey() }, CreatedProjectResponseSchema);
}

export const listProjectEvents = (projectId: string, after = 0) =>
  apiFetch(`${project(projectId)}/events?after=${after}`, { method: 'GET' }, ProjectEventsResponseSchema);

export function listProjectArtifacts(projectId: string, filters: { media_type?: string; channel?: string; q?: string } = {}) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) if (value) params.set(key, value);
  const query = params.toString();
  return apiFetch(`${project(projectId)}/artifacts${query ? `?${query}` : ''}`, { method: 'GET' }, ProjectArtifactsResponseSchema);
}

export const getWorkspace = (projectId: string) => apiFetch(`${project(projectId)}/workspace`, { method: 'GET' }, WorkspaceViewSchema);

// A07: verified copies of stored artifacts. None of these publish or approve anything.
export const materializeWorkspace = (projectId: string) =>
  apiFetch(`${project(projectId)}/workspace/materialize`, { method: 'POST' }, MaterializeReportSchema);

export const downloadPackage = (projectId: string, scope: 'approved' | 'working', profile: PackageProfile = 'everything') =>
  apiFetchBlob(`${project(projectId)}/workspace/package`, { scope, profile });

const zipBody = (file: Blob) => ({ method: 'POST', body: file, headers: { 'Content-Type': 'application/zip' } });

export const inspectPackage = (projectId: string, file: Blob) =>
  apiFetch(`${project(projectId)}/workspace/package/inspect`, zipBody(file), PackageInspectionSchema);

/** Carries out only the plan `inspectPackage` returned; the server refuses it if anything changed since. */
export const importPackage = (projectId: string, file: Blob, planHash: string) =>
  apiFetch(`${project(projectId)}/workspace/package/import?plan_hash=${encodeURIComponent(planHash)}`, zipBody(file), PackageImportReportSchema);

export const fetchArtifactFile = (projectId: string, artifactId: string, download = false) =>
  apiFetchBlob(`${project(projectId)}/artifacts/${encodeURIComponent(artifactId)}/content${download ? '?download=true' : ''}`);

export const recordArtifactRights = (projectId: string, artifactId: string, license: string) =>
  apiFetch(`${project(projectId)}/artifacts/${encodeURIComponent(artifactId)}/rights`, { method: 'POST', body: JSON.stringify({ license }) });

export const listThreads = (projectId: string) => apiFetch(`${project(projectId)}/threads`, { method: 'GET' }, ThreadsResponseSchema);

export const createThread = (projectId: string, title: string) =>
  apiFetch(`${project(projectId)}/threads`, { method: 'POST', body: JSON.stringify({ title }) }, ThreadResponseSchema);

export const listMessages = (projectId: string, threadId: string) =>
  apiFetch(`${project(projectId)}/threads/${encodeURIComponent(threadId)}/messages`, { method: 'GET' }, MessagesResponseSchema);

export function postMessage(projectId: string, threadId: string, body: string, activityType: ActivityType = 'MESSAGE') {
  return apiFetch(
    `${project(projectId)}/threads/${encodeURIComponent(threadId)}/messages`,
    { method: 'POST', body: JSON.stringify({ body, activity_type: activityType }) },
    MessageResponseSchema,
  );
}

export const listContentItems = (projectId: string) =>
  apiFetch(`${project(projectId)}/content/items`, { method: 'GET' }, ContentItemsResponseSchema);

export function transitionContentItem(projectId: string, itemId: string, target: ContentState, expectedVersion?: number) {
  return apiFetch(
    `${project(projectId)}/content/items/${encodeURIComponent(itemId)}/transition`,
    { method: 'POST', body: JSON.stringify({ target, expected_version: expectedVersion }) },
    ContentItemResponseSchema,
  );
}

export const getCalendar = (projectId: string) => apiFetch(`${project(projectId)}/calendar`, { method: 'GET' }, CalendarViewSchema);

export const getCalendarEntries = (projectId: string) =>
  apiFetch(`${project(projectId)}/calendar/entries`, { method: 'GET' }, CalendarEntriesResponseSchema);

/** What still keeps each of the project's channels from publishing for real. */
/** What was sent, and whether each channel could publish for real. */
export const getPublications = (projectId: string) =>
  apiFetch(`${project(projectId)}/publications`, { method: 'GET' }, PublicationsResponseSchema);

/** Take a published post down. `expectedState` is the state the operator was shown; the server answers 409 if it changed. */
export function withdrawPost(projectId: string, attemptId: string, input: { reason: string; expectedState: PublishedPost['state'] }) {
  const body = { reason: input.reason, expected_state: input.expectedState };
  return apiFetch(`${project(projectId)}/publications/${encodeURIComponent(attemptId)}/withdraw`, { method: 'POST', body: JSON.stringify(body) }, PublishedPostResponseSchema);
}

export const getMeasurements = (projectId: string) =>
  apiFetch(`${project(projectId)}/measurements`, { method: 'GET' }, MeasurementsResponseSchema);

export interface MeasurementInput {
  metric_input: string;
  value: number;
  unit: string;
  window_start: string;
  window_end: string;
  source_ref: string;
  scope: string;
  attribution_limits: string;
}

/** Record a number read from a real source. Only an approver's entry counts as confirmed. */
export const recordMeasurement = (projectId: string, input: MeasurementInput) =>
  apiFetch(`${project(projectId)}/measurements`, { method: 'POST', body: JSON.stringify(input) }, RecordedMeasurementSchema);

export const listImprovements = (projectId: string) =>
  apiFetch(`${project(projectId)}/improvements`, { method: 'GET' }, ImprovementsResponseSchema);

export const deriveImprovements = (projectId: string) =>
  apiFetch(`${project(projectId)}/improvements/derive`, { method: 'POST' }, ImprovementsResponseSchema);

/** Accepting records a review and changes nothing else. The server answers 409 if the evidence changed since it was shown. */
export function reviewImprovement(projectId: string, item: ImprovementCandidate, decision: 'ACCEPT' | 'DISMISS', reason: string) {
  const body = { decision, reason, expected_hash: item.content_hash };
  return apiFetch(`${project(projectId)}/improvements/${encodeURIComponent(item.candidate_id)}/review`, { method: 'POST', body: JSON.stringify(body) }, ImprovementResponseSchema);
}

const scheduledJob = (projectId: string, jobId: string) => `${project(projectId)}/scheduled-jobs/${encodeURIComponent(jobId)}`;

/** Move work that has not started. `expectedDueAt` is the time the operator was shown; the server answers 409 if it changed. */
export function moveScheduledJob(projectId: string, jobId: string, input: { expectedDueAt: string; scheduledFor: string }) {
  const body = { expected_due_at: input.expectedDueAt, scheduled_for: input.scheduledFor };
  return apiFetch(`${scheduledJob(projectId, jobId)}/move`, { method: 'POST', body: JSON.stringify(body) }, ScheduledJobResponseSchema);
}

export const cancelScheduledJob = (projectId: string, jobId: string) =>
  apiFetch(`${scheduledJob(projectId, jobId)}/cancel`, { method: 'POST' }, ScheduledJobResponseSchema);

const artifact = (projectId: string, artifactId: string) => `${project(projectId)}/artifacts/${encodeURIComponent(artifactId)}`;

/** C02: what revising this artifact with `contentText` would affect. Writes nothing. */
export function previewArtifactChange(projectId: string, artifactId: string, contentText: string) {
  return apiFetch(
    `${artifact(projectId, artifactId)}/preview`,
    { method: 'POST', body: JSON.stringify({ content_text: contentText }) },
    ChangePreviewResponseSchema,
  );
}

/**
 * Apply a revision bound to the preview the reviewer was shown. The server
 * recomputes the preview for this exact edit and answers 409 STALE_BASIS
 * unless its hash still equals `expectedPreviewHash`.
 */
export function reviseArtifact(
  projectId: string,
  artifactId: string,
  input: { expectedVersion: number; contentText: string; expectedPreviewHash: string },
) {
  const body = { expected_version: input.expectedVersion, content_text: input.contentText, expected_preview_hash: input.expectedPreviewHash };
  return apiFetch(`${artifact(projectId, artifactId)}/revisions`, { method: 'POST', body: JSON.stringify(body) }, ArtifactRevisionResponseSchema);
}

export const getPortfolio = () => apiFetch('/portfolio', { method: 'GET' }, PortfolioSchema);

export type { ArtifactRevisionResponse, CalendarEntry, CalendarView, ChangePreview, ChannelEligibility, Portfolio, PortfolioProject, PublishedPost, WorkspaceView } from '@amc/shared';
