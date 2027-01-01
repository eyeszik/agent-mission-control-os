import { z } from 'zod';

// Zod twins of the /avic route responses (services/langgraph/api/routes/avic.py) over
// services/langgraph/agency/avic. Parity is proven by packages/shared/tests/fixtures/avic.json,
// recorded by services/langgraph/tests/test_avic_contracts.py from a real render.

const hash = z.string().regex(/^[a-f0-9]{64}$/);
const assetId = z.string().regex(/^[a-z0-9][a-z0-9-]{0,39}$/);

export const AvicCheckResultSchema = z.enum(['PASS', 'FAIL', 'BLOCKED', 'NOT_MEASURED']);
export const AvicCapabilityStateSchema = z.enum(['IMPLEMENTED_VERIFIED', 'PARTIAL', 'PROPOSED', 'BLOCKED', 'PROVIDER_GAP', 'NOT_ADDED']);
export const AvicProfileStateSchema = z.enum([
  'IMPLEMENTED_VERIFIED', 'IMPLEMENTED_UNTESTED', 'PARTIAL', 'PROPOSED', 'BLOCKED', 'DEPRECATED', 'UNKNOWN',
]);
export const AvicEditOpSchema = z.enum(['recolor', 'change_text', 'set_geometry']);
export type AvicEditOp = z.infer<typeof AvicEditOpSchema>;

export const AvicCheckSchema = z.object({
  check: z.string(), level: z.string(), result: AvicCheckResultSchema, detail: z.string(),
}).strict();
export type AvicCheck = z.infer<typeof AvicCheckSchema>;

const StageEntry = z.object({
  artifact_id: z.string(), version: z.number().int(), action: z.enum(['created', 'revised', 'reused_unchanged']),
  sha256: hash.nullable(), role: z.string().optional(), file: z.string().optional(),
}).strict();

const EvaluationReport = z.object({
  schema_version: z.string(), scene_hash: hash, svg_sha256: hash, png_sha256: hash.nullable(), renderer: z.string(),
  renderer_version: z.string().nullable(), checks: z.array(AvicCheckSchema), metrics: z.record(z.string(), z.unknown()),
}).strict();

export const AvicCapabilitiesSchema = z.object({
  capabilities: z.array(z.object({ name: z.string(), state: AvicCapabilityStateSchema, limit: z.string(),
    tests: z.array(z.string()) }).strict()),
  style_profiles: z.array(z.object({ profile_id: z.string(), name: z.string(), state: AvicProfileStateSchema,
    notes: z.array(z.string()) }).strict()),
  renderer: z.object({ name: z.string(), state: AvicProfileStateSchema, blockers: z.array(z.string()),
    concurrency: z.number().int().min(1) }).strict(),
  brand: z.object({ source: z.string(), palette: z.record(z.string(), z.string()) }).strict(),
}).strict();
export type AvicCapabilities = z.infer<typeof AvicCapabilitiesSchema>;

export const AvicAssetListSchema = z.object({
  assets: z.array(z.object({ asset_id: assetId, scene_artifact: z.string(), version: z.number().int() }).strict()),
}).strict();

export const AvicAssetViewSchema = z.object({
  project_id: z.string(), asset_id: assetId, svg_sha256: hash, scene_hash: hash, style_profile: z.string(),
  output_profile: z.string(), width: z.number().int(), height: z.number().int(), exact_text: z.array(z.string()),
  stages: z.record(z.string(), z.object({ artifact_id: z.string(), version: z.number().int(), content_hash: hash.nullable() }).strict()),
  consistency: z.object({ consistent: z.boolean(), stale: z.array(z.string()) }).strict(),
  evaluation: z.object({ passed: z.boolean(), renderer: z.string().nullable(), renderer_version: z.string().nullable(),
    svg_sha256: hash.nullable(), png_sha256: hash.nullable(), checks: z.array(AvicCheckSchema) }).strict(),
  objects: z.array(z.object({ object_id: z.string(), semantic_role: z.string(), protected: z.boolean(), text: z.string().nullable(),
    fill: z.string().nullable(), stroke: z.string().nullable(), operations: z.array(AvicEditOpSchema) }).strict()),
  palette: z.record(z.string(), z.string()), brand_source: z.string(), brand_approved: z.boolean(),
  approvals: z.array(z.object({ approval_id: z.string(), status: z.string(), decision: z.string().nullable(),
    reviewer: z.string().nullable(), subject_hash: z.string().nullable(), current: z.boolean(), created_at: z.string() }).strict()),
  release: z.object({ release_allowed: z.boolean(), reasons: z.array(z.string()), approval_id: z.string().nullable(),
    svg_sha256: z.string().nullable(), external_effects: z.literal('none') }).strict().nullable(),
}).strict();
export type AvicAssetView = z.infer<typeof AvicAssetViewSchema>;

export const AvicCompileResponseSchema = z.object({
  asset_id: assetId, status: z.enum(['EVALUATED', 'REJECTED', 'BLOCKED']),
  candidate: z.record(z.string(), z.unknown()).optional(), evaluation: EvaluationReport.optional(),
  coverage: z.object({ coverage: z.number(), rows: z.array(z.record(z.string(), z.unknown())), unmapped: z.array(z.string()) })
    .strict().optional(),
  repairs: z.array(z.record(z.string(), z.unknown())).optional(), metrics: z.record(z.string(), z.unknown()).optional(),
  artifacts: z.record(z.string(), StageEntry).optional(), reasons: z.array(z.string()).optional(),
  intent: z.record(z.string(), z.unknown()).optional(), parent_kept: z.boolean().optional(),
}).strict();
export type AvicCompileResponse = z.infer<typeof AvicCompileResponseSchema>;

export const AvicEditResponseSchema = z.object({
  status: z.enum(['EVALUATED', 'REJECTED']), reasons: z.array(z.string()).optional(),
  transformations: z.array(z.object({ object_id: z.string(), field: z.string(), before: z.unknown(), after: z.unknown() }).passthrough())
    .optional(),
  metrics: z.record(z.string(), z.unknown()).optional(), artifacts: z.record(z.string(), StageEntry).optional(),
  evaluation: EvaluationReport.optional(), repairs: z.array(z.record(z.string(), z.unknown())).optional(),
  parent_kept: z.boolean().optional(),
}).strict();
export type AvicEditResponse = z.infer<typeof AvicEditResponseSchema>;

/** Body of a 409: the edit was made against an SVG that is no longer the head. Reload and re-apply. */
export const AvicConflictSchema = z.object({
  detail: z.object({ status: z.literal('CONFLICT'), reasons: z.array(z.string()) }).strict(),
}).strict();

export const AvicRecompileResponseSchema = z.object({
  status: z.enum(['EVALUATED', 'REJECTED']), already_consistent: z.boolean().optional(),
  metrics: z.record(z.string(), z.unknown()).optional(), artifacts: z.record(z.string(), StageEntry).optional(),
  reasons: z.array(z.string()).optional(), evaluation: EvaluationReport.optional(),
  repairs: z.array(z.record(z.string(), z.unknown())).optional(),
}).strict();
export type AvicRecompileResponse = z.infer<typeof AvicRecompileResponseSchema>;

export const AvicApprovalResponseSchema = z.union([
  z.object({ status: z.literal('PENDING'), approval_id: z.string(), approval_status: z.string(), subject_hash: hash })
    .passthrough(),
  z.object({ status: z.literal('BLOCKED'), reasons: z.array(z.string()) }).strict(),
]);
export type AvicApprovalResponse = z.infer<typeof AvicApprovalResponseSchema>;

export const AvicReleaseResponseSchema = z.object({
  status: z.enum(['RELEASED_LOCAL', 'BLOCKED']), reasons: z.array(z.string()),
  manifest: z.object({ release_allowed: z.boolean(), external_effects: z.literal('none'), approval_id: z.string().nullable(),
    source_hashes: z.record(z.string(), z.string()), quality: z.record(z.string(), z.string()) }).passthrough().nullable(),
  artifact: z.object({ artifact_id: z.string(), version: z.number().int(), sha256: hash }).strict().optional(),
}).strict();
export type AvicReleaseResponse = z.infer<typeof AvicReleaseResponseSchema>;

// ---- constructions: assets built from a recipe -------------------------------------------------------------

export const AvicAxisSchema = z.enum(['cycles', 'amplitude', 'phase', 'band_ratio']);
export type AvicAxis = z.infer<typeof AvicAxisSchema>;
export const AvicFindingSchema = z.enum(['PRESERVED', 'ALTERED', 'OMITTED', 'CONTRADICTED', 'UNVERIFIABLE', 'NOT_APPLICABLE']);
const evidenceLevel = z.enum(['NONE', 'E1', 'E2']);
const parameterValue = z.union([z.number(), z.string(), z.null(), z.array(z.unknown())]);

const DeclaredChange = z.object({ parameter: z.string(), before: parameterValue, after: parameterValue, unit: z.string() }).strict();

export const AvicParameterSchema = z.object({
  name: AvicAxisSchema, unit: z.string(), meaning: z.string(), default: z.number(), minimum: z.number().nullable(),
  maximum: z.number().nullable(), step: z.number().nullable(), choices: z.array(z.number()).nullable(), value: z.number(),
  locked: z.boolean(), fixed_by_brief: z.boolean(),
}).strict();
export type AvicParameter = z.infer<typeof AvicParameterSchema>;

export const AvicRegionSchema = z.object({
  region_id: z.string(), protected: z.boolean(), origin: z.enum(['USER_REQUIREMENT', 'DERIVED_FROM_RECIPE', 'UNKNOWN']),
  requirements: z.array(z.object({ requirement_id: z.string(), text: z.string(), origin: z.string(), compact_line: z.number().int().nullable(),
    expanded_line: z.number().int().nullable() }).strict()),
  brand_colour: z.string(), operators: z.array(z.string()), parameters: z.record(z.string(), z.union([z.number(), z.string()])),
  checks: z.record(z.string(), z.string()),
}).strict();
export type AvicRegion = z.infer<typeof AvicRegionSchema>;

export const AvicReconstructionSchema = z.object({
  status: z.enum(['VERIFIED', 'FAILED', 'BLOCKED']), svg_sha256: hash, recipe_hash: hash,
  levels: z.record(z.string(), z.enum(['PASS', 'FAIL', 'NOT_RUN'])),
  rendered: z.object({ status: z.enum(['PASS', 'FAIL', 'FAILED', 'BLOCKED', 'NOT_RUN']), difference: z.number().nullable(),
    png_identical: z.boolean() }).strict(),
  svg_class: z.enum(['BYTE_IDENTICAL', 'UNVERIFIED']),
  preview_class: z.enum(['BYTE_IDENTICAL', 'DETERMINISTIC_PIPELINE', 'UNVERIFIED']),
  process: z.record(z.string(), z.unknown()), capsule: z.record(z.string(), z.unknown()),
}).strict();
export type AvicReconstruction = z.infer<typeof AvicReconstructionSchema>;

export const AvicConstructionResponseSchema = z.object({
  asset_id: assetId,
  construction: z.object({
    recipe_hash: hash, svg_sha256: hash, brief_version: hash,
    parent: z.object({ asset_id: z.string().nullable(), recipe_hash: hash.nullable() }).strict(),
    parameters: z.array(AvicParameterSchema),
    operators: z.array(z.object({ operator_id: z.string(), version: z.string(), gives: z.string(), limit: z.string() }).strict()),
    regions: z.array(AvicRegionSchema),
    requirements: z.array(z.object({ requirement_id: z.string(), normalized_requirement: z.string(),
      priority: z.enum(['CRITICAL', 'MUST', 'SHOULD', 'OPTIONAL']), finding: AvicFindingSchema, level: evidenceLevel,
      acceptance_method: z.string(), source_span: z.string(), compact_line: z.number().int().nullable(),
      expanded_line: z.number().int().nullable() }).strict()),
    mapping: z.object({ mandatory: z.number().int(), mapped_mandatory: z.number().int(),
      coverage: z.union([z.number(), z.literal('NOT_APPLICABLE')]), detected_losses: z.array(z.string()),
      unverified_meanings: z.array(z.string()), gate: z.enum(['PASS', 'REVIEW', 'FAIL']) }).strict(),
    compact_prompt: z.string(), comparable: z.array(assetId),
    approval_state: z.enum(['APPROVED', 'REJECTED', 'PENDING', 'NOT_REQUESTED']), affected_by_change: z.array(z.string()),
    reconstruction: AvicReconstructionSchema.nullable(),
  }).strict().nullable(),
}).strict();
export type AvicConstruction = NonNullable<z.infer<typeof AvicConstructionResponseSchema>['construction']>;

export const AvicComparisonSchema = z.object({
  asset_id: assetId, candidate: assetId.nullable(), stored: z.boolean(), brief_departures: z.array(z.string()),
  declared: z.array(DeclaredChange), changed_objects: z.array(z.string()), unchanged_objects: z.number().int(),
  largest_shift_px: z.number(), unexpected: z.array(z.string()), protected_changed: z.array(z.string()),
  identity: z.object({ exact_text: z.boolean(), palette: z.boolean(), canvas: z.boolean(), letterforms: z.boolean() }).strict(),
  rendered: z.object({ status: z.enum(['MEASURED', 'NOT_RUN', 'FAIL']), changed_ratio: z.number().nullable(), detail: z.string() }).strict(),
  resources: z.object({ svg_bytes: z.array(z.number().int()), objects: z.array(z.number().int()) }).strict(),
  verdict: z.enum(['CONTROLLED', 'NOT_CONTROLLED', 'IDENTICAL']),
}).strict();
export type AvicComparison = z.infer<typeof AvicComparisonSchema>;

export const AvicAdjustResponseSchema = z.object({
  status: z.enum(['EVALUATED', 'REJECTED', 'BLOCKED']), asset_id: assetId, parent_asset_id: assetId,
  changed: z.array(DeclaredChange).optional(), reasons: z.array(z.string()).optional(),
  artifacts: z.record(z.string(), StageEntry).optional(), evaluation: EvaluationReport.optional(),
}).strict();
export type AvicAdjustResponse = z.infer<typeof AvicAdjustResponseSchema>;

// ---- visual notes: a criterion pinned to one exact proof ------------------------------------------------------

/** Ten-thousandths of the artwork, so no screen size, border or page chrome can enter. */
export const AvicNoteRegionSchema = z.object({
  x: z.number().int().min(0).max(10000), y: z.number().int().min(0).max(10000),
  width: z.number().int().min(100).max(10000), height: z.number().int().min(100).max(10000),
}).strict().refine((r) => r.x + r.width <= 10000 && r.y + r.height <= 10000, 'The region must lie inside the artwork');
export type AvicNoteRegion = z.infer<typeof AvicNoteRegionSchema>;

export const AvicProofRefSchema = z.object({
  asset_id: assetId, svg_version: z.number().int(), svg_sha256: hash, preview_version: z.number().int(), preview_sha256: hash,
}).strict();
export type AvicProofRef = z.infer<typeof AvicProofRefSchema>;

const NoteViewingSchema = z.object({
  display_width_css_px: z.number().int().nullable(), print_width_mm: z.number().int().nullable(), viewing_distance_mm: z.number().int().nullable(),
}).strict();
const NotePlacementSchema = z.object({ name: z.string(), medium: z.enum(['print', 'screen']) }).strict();
export type AvicNotePlacement = z.infer<typeof NotePlacementSchema>;
/** What a proof on screen stands for. PREVIEW_ONLY never supports a verdict. */
const NoteViewSchema = z.object({ basis: z.enum(['PREVIEW_ONLY', 'SCREEN_SIZE', 'SIMULATED_PRINT_SIZE']), width_px: z.number().int() }).strict();
export type AvicNoteView = z.infer<typeof NoteViewSchema>;

const NoteTarget = z.object({ element_id: z.string().nullable(), letterform: z.string().nullable(), region: AvicNoteRegionSchema }).strict();

export const AvicNoteReviewSchema = z.object({
  review_id: hash, approval_id: z.string().nullable(), status: z.enum(['PENDING', 'MET', 'NOT_MET', 'EXPIRED']),
  anchor: z.enum(['RESOLVED', 'REANCHORED']), candidate: AvicProofRefSchema, target: NoteTarget, current: z.boolean(),
  viewing: NoteViewingSchema, view: NoteViewSchema.refine((v) => v.basis !== 'PREVIEW_ONLY', 'A preview is not a reviewed size'),
  decided_by: z.object({ kind: z.enum(['AI', 'PERSON']), id: z.string() }).strict().nullable(), decided_at: z.string().nullable(),
  judgement: z.object({
    verdict: z.enum(['met', 'not_met']), reason: z.string(), provider: z.string(), model: z.string(), prompt_version: z.string(),
    prompt_sha256: hash, image_sha256: z.array(hash),
  }).strict().nullable(),
}).strict();
export type AvicNoteReview = z.infer<typeof AvicNoteReviewSchema>;

export const AvicNoteSchema = z.object({
  note_id: hash, observed: AvicProofRefSchema, target: NoteTarget, criterion: z.string(), placement: NotePlacementSchema,
  viewing: NoteViewingSchema.nullable(), view: NoteViewSchema, size_question: z.string().nullable(),
  author: z.string(), created_at: z.string(),
  candidates: z.array(z.object({ proof: AvicProofRefSchema, target: NoteTarget.nullable(), reanchor_reason: z.string().nullable() }).strict()),
  reviews: z.array(AvicNoteReviewSchema),
}).strict();
export type AvicNote = z.infer<typeof AvicNoteSchema>;

export const AvicNotesResponseSchema = z.object({
  asset_id: assetId, proofs: z.array(AvicProofRefSchema.extend({ created_at: z.string(), current: z.boolean() }).strict()),
  notes: z.array(AvicNoteSchema), elements: z.array(z.string()), placement: NotePlacementSchema.nullable(),
  reviewer: z.object({ agent_id: z.string(), state: z.enum(['CONFIGURED', 'NOT_CONFIGURED']), model: z.string().nullable(),
    reason: z.string().nullable() }).strict(),
}).strict();
export type AvicNotesResponse = z.infer<typeof AvicNotesResponseSchema>;

export const AvicNoteReviewResponseSchema = z.object({
  status: z.enum(['OPENED', 'REANCHOR_REQUIRED', 'CLARIFICATION_NEEDED', 'DECIDED', 'UNDECIDED', 'UNAVAILABLE']), reasons: z.array(z.string()),
  review: AvicNoteReviewSchema.nullable(),
}).strict();
export type AvicNoteReviewResponse = z.infer<typeof AvicNoteReviewResponseSchema>;
