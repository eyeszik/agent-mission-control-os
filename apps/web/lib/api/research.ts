import {
  KnowledgeCapsuleMetaSchema, ResearchStatusSchema, type KnowledgeCapsuleMeta, type RESEARCH_AREAS, type RIGHTS_CLASSES, type ResearchStatus,
} from '@amc/shared';
import { createFoundationArtifact, newKey } from './agencyOs';
import { apiFetch } from './client';

// Project research over the existing Project OS routes (api/routes/portfolio.py). Sources are supplied
// by a person: nothing here looks anything up on the web.

export type ResearchArea = (typeof RESEARCH_AREAS)[number];
export type RightsClass = (typeof RIGHTS_CLASSES)[number];
export interface SourceInput { questionId: string; area: ResearchArea; uri: string; text: string; rights: RightsClass; published: string }

/** A written document this project already holds, as the person saw it. */
export interface SeenDocument { artifact_id: string; version: number }

const base = (projectId: string): string => `/projects/${encodeURIComponent(projectId)}`;
const post = (body: unknown) => ({ method: 'POST', body: JSON.stringify(body), idempotencyKey: newKey() });
const anything = { parse: (input: unknown): unknown => input };
const field = (input: unknown, key: string): unknown => {
  if (typeof input !== 'object' || input === null || !(key in input)) throw new Error(`research: response missing '${key}'`);
  return (input as Record<string, unknown>)[key];
};
const oneSource = { parse: (input: unknown): KnowledgeCapsuleMeta => KnowledgeCapsuleMetaSchema.parse(field(input, 'item')) };
const allSources = { parse: (input: unknown): KnowledgeCapsuleMeta[] => KnowledgeCapsuleMetaSchema.array().parse(field(input, 'items')) };

/**
 * Save a written document: the first save creates it, each later one adds a version. The server refuses
 * a save based on a version that is no longer the newest, so nobody's text is replaced unseen.
 */
export async function saveDocument(projectId: string, type: 'research_brief' | 'automation_spec', text: string, seen: SeenDocument | null): Promise<number> {
  if (!seen) { await createFoundationArtifact(projectId, type, text); return 1; }
  await apiFetch(`${base(projectId)}/artifacts/${encodeURIComponent(seen.artifact_id)}/revisions`,
    post({ expected_version: seen.version, content_text: text }), anything);
  return seen.version + 1;
}

export const getResearch = (projectId: string): Promise<ResearchStatus> =>
  apiFetch(`${base(projectId)}/research`, { method: 'GET' }, ResearchStatusSchema);
export const listSources = (projectId: string): Promise<KnowledgeCapsuleMeta[]> =>
  apiFetch(`${base(projectId)}/knowledge`, { method: 'GET' }, allSources);
export const askQuestion = (projectId: string, area: ResearchArea, text: string): Promise<unknown> =>
  apiFetch(`${base(projectId)}/research/questions`, post({ question_id: `own-${newKey().toLowerCase().slice(0, 40)}`, area, text }), anything);
export const addSource = (projectId: string, s: SourceInput): Promise<KnowledgeCapsuleMeta> =>
  apiFetch(`${base(projectId)}/research/sources`, post({
    method: 'IMPORTED', question_id: s.questionId, domain: s.area, source_uri: s.uri, text: s.text, rights_declared: s.rights,
    published_at: s.published || null, fetched_at: new Date().toISOString(),
  }), oneSource);
export const linkSource = (projectId: string, questionId: string, itemId: string): Promise<unknown> =>
  apiFetch(`${base(projectId)}/research/questions/${encodeURIComponent(questionId)}/evidence`, post({ item_id: itemId }), anything);
/** The score a source needs to verify an answer, as the server applies it. */
const floor = { parse: (input: unknown): number => Number(field(input, 'authority_floor')) };
export const reviewSource = (projectId: string, itemId: string, accept: boolean): Promise<number> =>
  apiFetch(`${base(projectId)}/knowledge/${encodeURIComponent(itemId)}/review`, post({ accept }), floor);
