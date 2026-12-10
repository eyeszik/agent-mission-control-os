import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import { OperationsRecoveryOverviewSchema } from '../src/schemas/recovery';

// Recorded from the real API by services/langgraph/tests/test_operations_recovery.py.
const fixture = JSON.parse(readFileSync(join(__dirname, 'fixtures', 'operations-recovery.json'), 'utf-8'));

describe('recovery overview Zod twin parses real backend responses', () => {
  it.each([['empty', fixture.empty], ['attention', fixture.attention]])('%s', (_name, body) => {
    expect(() => OperationsRecoveryOverviewSchema.parse(body)).not.toThrow();
  });

  it('rejects a response that claims attention with every count at zero', () => {
    expect(OperationsRecoveryOverviewSchema.safeParse({ ...fixture.empty, attention_required: true }).success).toBe(false);
  });

  it('rejects an upgrade from observed state to verified recoverability', () => {
    expect(OperationsRecoveryOverviewSchema.safeParse({ ...fixture.attention, evidence: 'VERIFIED_RECOVERABLE' }).success).toBe(false);
  });
});
