import { describe, expect, it } from 'vitest';
import type { AgencyRun } from '@amc/shared';
import { deliveryProblem } from '../lib/runs/followRun';

const run = (status: AgencyRun['status']) => ({ run_id: 'r', status }) as AgencyRun;

describe('what a settled run says about its delivery', () => {
  it('names a delivery that did not happen', () => {
    expect(deliveryProblem(run('failed'))).toContain('Delivery failed');
    expect(deliveryProblem(run('cancelled'))).toContain('cancelled');
  });

  it('says nothing about a delivered run', () => {
    expect(deliveryProblem(run('completed'))).toBeNull();
  });
});
