import { z } from 'zod';

// Twin of services/langgraph/agency/engineering/repair_view.py (GET /projects/{id}/repairs and /repairs/{job_id}).
// Read only: a decision is made at /approvals/{id}/decide, and `delivered` is always false because approving applies nothing.
const nullableString = z.string().nullable();
const ChecksSchema = z.record(z.string(), z.string());

export const RepairTextSchema = z.object({ text: z.string(), hidden: z.boolean(), cut: z.boolean() }).strict();

export const RepairStageSchema = z.enum([
  'DECISION_NEEDED', 'WORKING', 'APPROVED', 'REJECTED', 'SUPERSEDED', 'BLOCKED', 'NO_REPAIR', 'STOPPED', 'UNCONFIRMED',
  'FAILING_IN_CI', 'PASSING_AGAIN',
]);

export const RepairSummarySchema = z.object({
  job_id: z.string(),
  check_id: z.string(),
  source: z.enum(['IDE', 'CI', 'OPERATOR']),
  message: RepairTextSchema,
  stage: RepairStageSchema,
  state: z.string(),
  files: z.array(z.string()),
  branch: nullableString,
  artifact_id: nullableString,
  created_at: z.string(),
  updated_at: z.string(),
}).strict();

export const RepairQueueSchema = z.object({
  project_id: z.string(),
  observed_at: z.string(),
  mode: z.enum(['local', 'disabled']),
  total: z.number().int().nonnegative(),
  items: z.array(RepairSummarySchema),
}).strict();

export const RepairApprovalSchema = z.object({
  approval_id: z.string(),
  status: z.enum(['pending', 'resolved', 'stale']),
  decision: z.enum(['approve', 'reject']).nullable(),
  reviewer: nullableString,
  created_at: z.string(),
  decided_at: nullableString,
  stale_reason: nullableString,
  artifact_version: z.string(),
  content_hash: z.string(),
}).strict();

export const RepairAttemptSchema = z.object({
  number: z.number().int().positive(),
  intent: z.string(),
  status: nullableString,
  code: nullableString,
  hypothesis: RepairTextSchema.nullable(),
  checks: ChecksSchema,
  output: RepairTextSchema.nullable(),
  started_at: z.string(),
  finished_at: nullableString,
}).strict();

export const RepairEvidenceSchema = z.object({
  state: z.enum(['NOT_PRODUCED', 'VERIFIED', 'UNAVAILABLE', 'MISMATCH']),
  artifact_id: nullableString,
  version: z.number().int().nullable(),
  content_hash: nullableString,
  proposal: z.object({ attempt: z.number().int(), patch: RepairTextSchema, patch_digest: z.string() }).strict().nullable(),
  validation: z.object({ verifier: z.string(), verdict: z.string(), before: ChecksSchema, after: ChecksSchema }).strict().nullable(),
  limits: z.array(z.string()),
}).strict().refine((e) => e.state === 'VERIFIED' || (e.proposal === null && e.validation === null), {
  message: 'evidence that was not read back and matched must not carry a proposal or a verification',
});

export const RepairCiSchema = z.object({
  run_number: z.number().int().positive(),
  run_url: z.string().regex(/^https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/actions\/runs\/\d+$/),
  first_run_number: z.number().int().positive(),
  jobs: z.array(z.string()),
  command: nullableString,
  passed_in_run: z.number().int().positive().nullable(),
}).strict();

export const RepairDetailSchema = RepairSummarySchema.extend({
  project_id: z.string(),
  observed_at: z.string(),
  reasons: z.array(z.string()),
  report: z.object({
    event_id: z.string(),
    baseline_sha: z.string(),
    message: RepairTextSchema,
    regression_checks: z.array(z.string()),
    context_paths: z.array(z.string()),
    submitted_by: z.string(),
  }).strict(),
  ci: RepairCiSchema.nullable(),
  attempts: z.array(RepairAttemptSchema),
  attempts_allowed: z.number().int().positive(),
  evidence: RepairEvidenceSchema,
  approval: RepairApprovalSchema.nullable(),
  may_decide: z.object({ approve: z.boolean(), reject: z.boolean(), reason: nullableString }).strict(),
  acknowledged: z.boolean(),
  delivered: z.literal(false),
  history: z.array(z.object({ at: z.string(), from_state: z.string(), to_state: z.string(), reason: RepairTextSchema }).strict()),
}).strict();

export type RepairText = z.infer<typeof RepairTextSchema>;
export type RepairStage = z.infer<typeof RepairStageSchema>;
export type RepairSummary = z.infer<typeof RepairSummarySchema>;
export type RepairQueue = z.infer<typeof RepairQueueSchema>;
export type RepairApproval = z.infer<typeof RepairApprovalSchema>;
export type RepairAttempt = z.infer<typeof RepairAttemptSchema>;
export type RepairEvidence = z.infer<typeof RepairEvidenceSchema>;
export type RepairCi = z.infer<typeof RepairCiSchema>;
export type RepairDetail = z.infer<typeof RepairDetailSchema>;
