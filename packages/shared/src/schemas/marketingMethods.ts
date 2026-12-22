import { z } from 'zod';

/**
 * Zod twin of services/langgraph/agency/skills/marketing/contracts.py.
 * tests/fixtures/marketing-methods.json is recorded from the real API by
 * services/langgraph/tests/test_marketing_contracts.py.
 */
export const MarketingPhaseSchema = z.enum([
  'DISCOVERY', 'STRATEGY', 'PRODUCTION', 'DISTRIBUTION', 'MEASUREMENT', 'OPTIMIZATION',
]);

export const MarketingMethodSchema = z
  .object({
    method_id: z.string().min(1),
    category: z.string().min(1),
    capability: z.string().min(1),
    allowed_phases: z.array(MarketingPhaseSchema).min(1),
    required_inputs: z.array(z.string()),
    identity_required: z.boolean(),
    roles: z.array(z.string()),
  })
  .strict();

export const MarketingCatalogSchema = z
  .object({ methods: z.array(MarketingMethodSchema), source_configured: z.boolean(), guidable_roles: z.array(z.string()) })
  .strict();

export const MarketingIdentitySchema = z
  .object({
    brand_id: z.string().nullable(),
    approved: z.boolean(),
    resolution_hash: z.string().nullable(),
    gap: z.string().nullable(),
  })
  .strict();

export const MarketingRouteSchema = z
  .object({
    status: z.enum(['SELECTED', 'NO_MATCH', 'MISSING_INPUT', 'IDENTITY_NOT_APPROVED', 'NO_ELIGIBLE_METHOD']),
    selected: z.array(
      z.object({ method_id: z.string(), score: z.number(), readiness: z.string(), capability: z.string() }).strict(),
    ),
    identity: MarketingIdentitySchema,
  })
  .strict();

export const MarketingBriefMethodSchema = z
  .object({
    method_id: z.string(),
    capability: z.string(),
    artifact_type: z.string(),
    required_inputs: z.array(z.string()),
    procedure_status: z.enum([
      'LOADED', 'SOURCE_UNAVAILABLE', 'NOT_INDEXED', 'NOT_LOADABLE', 'HASH_MISMATCH', 'QUARANTINED',
    ]),
    procedure_sha256: z.string().nullable(),
  })
  .strict();

export const MarketingBriefDocumentSchema = z
  .object({
    brief_schema: z.literal('amc-marketing-method-brief/v1'),
    objective: z.string(),
    role_id: z.string(),
    methods: z.array(MarketingBriefMethodSchema).min(1),
    identity: MarketingIdentitySchema,
    authority: z.literal('PROCEDURAL_NON_AUTHORITATIVE'),
  })
  .strict();

const artifactHead = {
  artifact_id: z.string().min(1),
  version: z.number().int().min(1),
  content_hash: z.string(),
};

export const MarketingBriefCreatedSchema = z
  .object({ ...artifactHead, action: z.string(), brief: MarketingBriefDocumentSchema })
  .strict();

export const MarketingBriefDetailSchema = z
  .object({ ...artifactHead, identity_current: z.boolean().nullable(), brief: MarketingBriefDocumentSchema })
  .strict();

export const MarketingBriefSummarySchema = z
  .object({ ...artifactHead, status: z.string(), role_id: z.string(), objective: z.string(), method_ids: z.array(z.string()) })
  .strict();

export const MarketingBriefListSchema = z.object({ briefs: z.array(MarketingBriefSummarySchema) }).strict();

export type MarketingPhase = z.infer<typeof MarketingPhaseSchema>;
export type MarketingCatalog = z.infer<typeof MarketingCatalogSchema>;
export type MarketingMethod = z.infer<typeof MarketingMethodSchema>;
export type MarketingIdentity = z.infer<typeof MarketingIdentitySchema>;
export type MarketingRoute = z.infer<typeof MarketingRouteSchema>;
export type MarketingBriefCreated = z.infer<typeof MarketingBriefCreatedSchema>;
export type MarketingBriefDetail = z.infer<typeof MarketingBriefDetailSchema>;
export type MarketingBriefSummary = z.infer<typeof MarketingBriefSummarySchema>;
export type MarketingBriefList = z.infer<typeof MarketingBriefListSchema>;
