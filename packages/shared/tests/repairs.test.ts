import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import { RepairDetailSchema, RepairQueueSchema } from '../src/schemas/repairs';

// Recorded from the real API by services/langgraph/tests/test_repair_view.py.
const fixture = JSON.parse(readFileSync(join(__dirname, 'fixtures', 'repairs.json'), 'utf-8'));

describe('repairs Zod twin parses real backend responses', () => {
  it('parses the queue', () => expect(() => RepairQueueSchema.parse(fixture.queue)).not.toThrow());

  it.each(['waiting', 'approved', 'stopped', 'failing_in_ci'])('parses a repair that is %s', (name) => {
    expect(() => RepairDetailSchema.parse(fixture[name])).not.toThrow();
  });

  it('refuses a response that claims an approved repair was applied', () => {
    expect(RepairDetailSchema.safeParse({ ...fixture.approved, delivered: true }).success).toBe(false);
  });

  it('refuses a run link that leaves GitHub', () => {
    const ci = { ...fixture.failing_in_ci.ci, run_url: 'javascript:alert(1)//https://github.com/a/b/actions/runs/1' };
    expect(RepairDetailSchema.safeParse({ ...fixture.failing_in_ci, ci }).success).toBe(false);
  });

  it('refuses a proposal taken from evidence that was not verified', () => {
    const evidence = { ...fixture.waiting.evidence, state: 'MISMATCH' };
    expect(RepairDetailSchema.safeParse({ ...fixture.waiting, evidence }).success).toBe(false);
  });
});
