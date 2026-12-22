import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AgencyRun } from '@amc/shared';
import { getAgencyRun } from '../lib/api/agency';
import { followRun, isFinished, leftTheQueue } from '../lib/runs/followRun';

vi.mock('../lib/api/agency', () => ({ getAgencyRun: vi.fn() }));

const run = (status: AgencyRun['status']) => ({ run_id: 'run-1', status }) as AgencyRun;
const TIMING = { intervalMs: 1000, maxReads: 3 };

describe('followRun', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.mocked(getAgencyRun).mockReset();
  });
  afterEach(() => vi.useRealTimers());

  it('reads until the run has left the queue, then reports it once', async () => {
    vi.mocked(getAgencyRun)
      .mockResolvedValueOnce(run('queued'))
      .mockRejectedValueOnce(new Error('brief outage'))
      .mockResolvedValue(run('needs_approval'));
    const seen = vi.fn();
    followRun('run-1', leftTheQueue, seen, TIMING);
    await vi.advanceTimersByTimeAsync(10_000);
    expect(seen.mock.calls).toEqual([[run('needs_approval')]]);
    expect(getAgencyRun).toHaveBeenCalledTimes(3);
  });

  it('gives up after its read budget', async () => {
    vi.mocked(getAgencyRun).mockResolvedValue(run('queued'));
    const seen = vi.fn();
    followRun('run-1', leftTheQueue, seen, TIMING);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(getAgencyRun).toHaveBeenCalledTimes(3);
    expect(seen).not.toHaveBeenCalled();
  });

  it('stops when asked', async () => {
    const stop = followRun('run-1', leftTheQueue, vi.fn(), TIMING);
    stop();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(getAgencyRun).not.toHaveBeenCalled();
  });

  it('knows that an approval gate is past the queue but not finished', () => {
    expect([leftTheQueue(run('running')), leftTheQueue(run('needs_approval'))]).toEqual([false, true]);
    expect([isFinished(run('needs_approval')), isFinished(run('delivering')), isFinished(run('completed'))])
      .toEqual([false, false, true]);
  });
});
