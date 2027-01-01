import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import {
  AvicAdjustResponseSchema,
  AvicApprovalResponseSchema,
  AvicAssetListSchema,
  AvicAssetViewSchema,
  AvicCapabilitiesSchema,
  AvicComparisonSchema,
  AvicCompileResponseSchema,
  AvicConstructionResponseSchema,
  AvicConflictSchema,
  AvicEditResponseSchema,
  AvicNoteReviewResponseSchema,
  AvicNoteSchema,
  AvicNotesResponseSchema,
  AvicRecompileResponseSchema,
  AvicReconstructionSchema,
  AvicReleaseResponseSchema,
} from '../src/schemas/avic';

// Recorded from the real backend by services/langgraph/tests/test_avic_contracts.py.
const fixture = JSON.parse(readFileSync(join(__dirname, 'fixtures', 'avic.json'), 'utf-8'));

describe('AVIC Zod twins parse real backend output', () => {
  const cases: [string, { parse: (v: unknown) => unknown }, unknown][] = [
    ['capabilities', AvicCapabilitiesSchema, fixture.capabilities],
    ['asset list', AvicAssetListSchema, fixture.asset_list],
    ['compile response', AvicCompileResponseSchema, fixture.compile_response],
    ['asset view', AvicAssetViewSchema, fixture.asset_view],
    ['asset view after release attempt', AvicAssetViewSchema, fixture.asset_view_after],
    ['edit response', AvicEditResponseSchema, fixture.edit_response],
    ['conflict', AvicConflictSchema, fixture.conflict],
    ['recompile response', AvicRecompileResponseSchema, fixture.recompile_response],
    ['approval response', AvicApprovalResponseSchema, fixture.approval_response],
    ['construction', AvicConstructionResponseSchema, fixture.construction],
    ['ordinary asset without a construction', AvicConstructionResponseSchema, fixture.no_construction],
    ['change preview', AvicComparisonSchema, fixture.change_preview],
    ['comparison', AvicComparisonSchema, fixture.comparison],
    ['adjust response', AvicAdjustResponseSchema, fixture.adjust_response],
    ['refused adjustment', AvicAdjustResponseSchema, fixture.adjust_rejected],
    ['reconstruction', AvicReconstructionSchema, fixture.reconstruction],
    ['visual note', AvicNoteSchema, fixture.note],
    ['note without a size', AvicNoteSchema, fixture.note_without_size],
    ['question about the size', AvicNoteReviewResponseSchema, fixture.note_size_question],
    ['requested note review', AvicNoteReviewResponseSchema, fixture.note_review],
    ['AI verdict on a note', AvicNoteReviewResponseSchema, fixture.note_verdict],
    ['notes with a verdict', AvicNotesResponseSchema, fixture.notes],
    ['asset without notes', AvicNotesResponseSchema, fixture.no_notes],
    ['release response', AvicReleaseResponseSchema, fixture.release_response],
  ];
  for (const [name, schema, value] of cases) {
    it(`parses the ${name}`, () => expect(() => schema.parse(value)).not.toThrow());
  }

  it('keeps an unapproved release blocked and effect-free', () => {
    const release = AvicReleaseResponseSchema.parse(fixture.release_response);
    expect(release.status).toBe('BLOCKED');
    expect(release.manifest?.external_effects).toBe('none');
    expect(AvicAssetViewSchema.parse(fixture.asset_view_after).release?.release_allowed).toBe(false);
  });

  it('refuses a construction with a field it does not know', () => {
    const c = fixture.construction.construction;
    expect(() => AvicConstructionResponseSchema.parse({ asset_id: 'frequency', construction: { ...c, approved: true } })).toThrow();
  });

  it('refuses a review whose only size is the preview', () => {
    const { review } = fixture.note_verdict;
    const preview = { ...review, view: { basis: 'PREVIEW_ONLY', width_px: 448 } };
    expect(() => AvicNoteReviewResponseSchema.parse({ ...fixture.note_verdict, review: preview })).toThrow();
  });

  it('labels an AI verdict as an AI verdict', () => {
    const { review } = AvicNoteReviewResponseSchema.parse(fixture.note_verdict);
    expect(review?.decided_by?.kind).toBe('AI');
    expect(review?.judgement?.verdict).toBe('met');
  });

  it('refuses a release manifest that claims an external effect', () => {
    expect(() => AvicReleaseResponseSchema.parse({
      ...fixture.release_response, manifest: { ...fixture.release_response.manifest, external_effects: 'published' },
    })).toThrow();
  });
});
