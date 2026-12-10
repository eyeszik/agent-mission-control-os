import { z } from 'zod';

// Twin of services/langgraph/api/routes/operations.py RecoveryOverview (GET /operations/recovery).
// Observed state only: a listed item needs attention; it is never proof that it is recoverable.
export const OperationsRecoveryKindSchema = z.enum([
  'interrupted_jobs',
  'dead_letter_jobs',
  'interrupted_durable_jobs',
  'stuck_durable_jobs',
  'unconfirmed_intents',
  'failed_outbox',
  'pending_approvals',
  'unresolved_actions',
]);

export const OperationsRecoveryItemSchema = z.object({
  ref: z.string(),
  project_id: z.string(),
  state: z.string(),
  since: z.string().nullable(),
}).strict();

export const OperationsRecoverySignalSchema = z.object({
  kind: OperationsRecoveryKindSchema,
  count: z.number().int().nonnegative(),
  items: z.array(OperationsRecoveryItemSchema).max(20),
  action: z.string(),
}).strict();

export const OperationsRecoveryOverviewSchema = z.object({
  tenant_id: z.string(),
  project_id: z.string().nullable(),
  observed_at: z.string(),
  evidence: z.literal('OBSERVED_STATE_ONLY'),
  attention_required: z.boolean(),
  signals: z.array(OperationsRecoverySignalSchema),
}).strict().refine(
  (o) => o.attention_required === o.signals.some((s) => s.count > 0),
  { message: 'attention_required must equal "some signal has a non-zero count"' },
);

export type OperationsRecoveryKind = z.infer<typeof OperationsRecoveryKindSchema>;
export type OperationsRecoveryOverview = z.infer<typeof OperationsRecoveryOverviewSchema>;
