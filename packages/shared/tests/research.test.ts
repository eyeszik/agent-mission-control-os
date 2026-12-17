import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import { DecisionLineageSchema, ResearchStatusSchema } from '../src';

// Recorded from the real API flow by
// services/langgraph/tests/test_project_research_contracts.py, which fails on drift.
const fixture = JSON.parse(readFileSync(join(__dirname, 'fixtures', 'research.json'), 'utf-8'));

describe('research contracts', () => {
  it('parses the recorded research status', () => {
    const status = ResearchStatusSchema.parse(fixture.status);
    expect(status.sufficiency.release_blocked).toBe(true);
    expect(status.questions[0].status).toBe('PROVISIONAL');
  });

  it('parses the recorded decision lineage and keeps it unapproved', () => {
    const lineage = DecisionLineageSchema.parse(fixture.lineage);
    expect(lineage.approved).toBe(false);
    expect(lineage.evidence[0].receipt?.method).toBe('PUBLIC_FETCH');
    expect(lineage.approval_blockers.length).toBeGreaterThan(0);
  });

  it('rejects a receipt that claims the source body was stored', () => {
    const tampered = structuredClone(fixture.lineage);
    tampered.evidence[0].receipt.body_stored = true;
    expect(DecisionLineageSchema.safeParse(tampered).success).toBe(false);
  });
});
