import { z } from 'zod';
import { KnowledgeCapsuleMetaSchema, MemoryRecordSchema } from './projectOs';

// Twin of services/langgraph/agency/project_os/research.py. The vocabularies are
// checked against the Python enums by services/langgraph/tests/test_project_research_contracts.py,
// which also generates tests/fixtures/research.json from the real code path.
export const RESEARCH_AREAS = [
  'business',
  'market',
  'audience',
  'competitors',
  'creative',
  'digital',
  'communications',
  'synthesis'
] as const;
export const ACQUISITION_METHODS = ['PUBLIC_FETCH', 'IMPORTED', 'FIXTURE'] as const;
export const EVIDENCE_REF_STATUSES = [
  'VERIFIED',
  'BELOW_FLOOR',
  'AWAITING_REVIEW',
  'CONTRADICTED',
  'REJECTED',
  'SYNTHETIC',
  'MISSING',
  'MALFORMED'
] as const;
export const QUESTION_STATUSES = ['SUPPORTED', 'PROVISIONAL', 'UNRESOLVED', 'NOT_APPLICABLE'] as const;

export const ResearchAreaSchema = z.enum(RESEARCH_AREAS);
export const AcquisitionMethodSchema = z.enum(ACQUISITION_METHODS);
export const EvidenceRefStatusSchema = z.enum(EVIDENCE_REF_STATUSES);
export const QuestionStatusSchema = z.enum(QUESTION_STATUSES);

export const ResearchQuestionViewSchema = z
  .object({
    question_id: z.string().regex(/^[a-z0-9][a-z0-9_.-]{0,62}$/),
    area: ResearchAreaSchema,
    text: z.string().min(8).max(500),
    consequential: z.boolean(),
    not_applicable_reason: z.string().nullable(),
    evidence_refs: z.array(z.string()),
    status: QuestionStatusSchema,
    evidence: z.record(z.string(), EvidenceRefStatusSchema)
  })
  .strict();

export const ResearchSufficiencySchema = z
  .object({
    questions: z.number().int().nonnegative(),
    counts: z.record(QuestionStatusSchema, z.number().int().nonnegative()),
    blocking_questions: z.array(z.string()),
    release_blocked: z.boolean(),
    reasons: z.array(z.string())
  })
  .strict();

export const ResearchStatusSchema = z
  .object({
    project_id: z.string(),
    public_fetch_enabled: z.boolean(),
    sufficiency: ResearchSufficiencySchema,
    questions: z.array(ResearchQuestionViewSchema)
  })
  .strict();

export const AcquisitionReceiptSchema = z
  .object({ method: AcquisitionMethodSchema, body_stored: z.literal(false) })
  .passthrough();

export const EvidenceLineageSchema = z
  .object({
    ref: z.string(),
    status: EvidenceRefStatusSchema,
    capsule: KnowledgeCapsuleMetaSchema.nullable(),
    receipt: AcquisitionReceiptSchema.nullable()
  })
  .strict();

export const DecisionLineageSchema = z
  .object({
    decision: MemoryRecordSchema,
    evidence: z.array(EvidenceLineageSchema),
    questions: z.array(z.string()),
    approval_blockers: z.array(z.string()),
    approved: z.boolean()
  })
  .strict();

export type ResearchStatus = z.infer<typeof ResearchStatusSchema>;
export type DecisionLineage = z.infer<typeof DecisionLineageSchema>;
export type EvidenceRefStatus = z.infer<typeof EvidenceRefStatusSchema>;
