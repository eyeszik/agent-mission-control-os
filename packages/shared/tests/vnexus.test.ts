import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import {
  ArtDirectionClaimSchema,
  AuditResponseSchema,
  BranchComparisonSchema,
  BranchSchema,
  BrandSchema,
  BrandStartSchema,
  CompareResponseSchema,
  GenomeDocumentSchema,
  GenomeVersionSchema,
  GraphViewSchema,
  ImmuneScanSchema,
  ImpactSchema,
  MediaJobSchema,
  PromptInventorySchema,
  ProviderSchema,
  ReadinessSchema,
  ResearchInvalidationSchema,
  ResearchRegenerationSchema,
  ResearchSweepSchema,
  ResolveResponseSchema,
  TwinSnapshotSchema,
} from '../src/schemas/vnexus';

// Recorded from the real API by services/langgraph/tests/test_vnexus_contracts.py.
const fixture = JSON.parse(readFileSync(join(__dirname, 'fixtures', 'vnexus.json'), 'utf-8'));

describe('VNEXUS Zod twins parse real backend responses', () => {
  const cases: [string, { parse: (v: unknown) => unknown }, unknown][] = [
    ['brand', BrandSchema, fixture.brand],
    ['brand start', BrandStartSchema, fixture.brand_start],
    ['genome version', GenomeVersionSchema, fixture.version],
    ['readiness', ReadinessSchema, fixture.readiness],
    ['resolve', ResolveResponseSchema, fixture.resolve],
    ['compare', CompareResponseSchema, fixture.compare],
    ['audit', AuditResponseSchema, fixture.audit],
    ['branch', BranchSchema, fixture.branch],
    ['branch comparison', BranchComparisonSchema, fixture.branch_comparison],
    ['graph', GraphViewSchema, fixture.graph],
    ['impact', ImpactSchema, fixture.impact],
    ['research regeneration', ResearchRegenerationSchema, fixture.research_regeneration],
    ['research invalidation', ResearchInvalidationSchema, fixture.research_invalidation],
    ['research sweep', ResearchSweepSchema, fixture.research_sweep],
    ['media job', MediaJobSchema, fixture.media_job],
    ['immune scan', ImmuneScanSchema, fixture.immune_scan],
    ['twin', TwinSnapshotSchema, fixture.twin],
    ['prompt inventory', PromptInventorySchema, fixture.prompt_inventory],
  ];
  it.each(cases)('%s', (_name, schema, value) => {
    expect(() => schema.parse(value)).not.toThrow();
  });

  it('every provider and art-direction claim parses', () => {
    for (const p of fixture.providers) ProviderSchema.parse(p);
    for (const c of fixture.art_direction_claims) ArtDirectionClaimSchema.parse(c);
    expect(fixture.providers.some((p: { status: string }) => p.status === 'DISABLED')).toBe(true);
  });

  it('rejects drift: unknown keys and wrong enums fail', () => {
    expect(() => GenomeVersionSchema.parse({ ...fixture.version, tenant_secret: 'x' })).toThrow();
    expect(() => MediaJobSchema.parse({ ...fixture.media_job, state: 'GENERATED' })).toThrow();
    expect(() => GenomeDocumentSchema.parse({ ...fixture.version.document, schema_version: 'v0' })).toThrow();
  });

  it('a populated research sweep nests per-brand invalidation results and skipped brands', () => {
    const populated = {
      ...fixture.research_sweep,
      status: 'PARTIAL',
      results: [fixture.research_invalidation],
      skipped: [{ brand_id: 'brand-x', reason: 'FORBIDDEN' }],
    };
    expect(() => ResearchSweepSchema.parse(populated)).not.toThrow();
    expect(() => ResearchSweepSchema.parse({ ...populated, status: 'APPROVED' })).toThrow();
    expect(() => ResearchSweepSchema.parse({ ...populated, skipped: [{ brand_id: 'brand-x' }] })).toThrow();
    // Free-text reasons (exception messages) are not part of the contract.
    expect(() => ResearchSweepSchema.parse({ ...populated, skipped: [{ brand_id: 'brand-x', reason: 'PermissionError: x' }] })).toThrow();
  });

  it('records what the contract means, not only its shape', () => {
    expect(fixture.media_job.state).toBe('QC_PASSED');
    expect(fixture.media_job.claimable_as_generated).toBe(true);
    // A technical pass is neither source-rights clearance nor release authority.
    expect(fixture.media_job.qc.scope).toBe('TECHNICAL_FORMAT_CHECKS_ONLY');
    expect(fixture.media_job.qc.rights_status).toBe('NOT_MEASURED');
    expect(fixture.media_job.qc.release_decision).toBe('NOT_EVALUATED');
    expect(fixture.media_job.qc.checks.some((c) => c.check === 'source_rights')).toBe(false);
    expect(fixture.prompt_inventory.expected_originals).toBe(14);
    expect(fixture.audit.verification.intact).toBe(true);
  });
});
