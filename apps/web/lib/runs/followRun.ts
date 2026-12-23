import { useCallback, useEffect, useRef } from 'react';
import type { AgencyRun } from '@amc/shared';
import { getAgencyRun } from '../api/agency';
import { getLogger } from '../logger';

// Background execution (required in production) answers a submit or a resume
// before the worker has done it, so the page reads the run until it has.

export const leftTheQueue = (run: AgencyRun): boolean => run.status !== 'queued' && run.status !== 'running';

export const isFinished = (run: AgencyRun): boolean =>
  ['completed', 'rejected', 'failed', 'cancelled'].includes(run.status);

/** Why a run that was approved ended without a delivery, or null when it did not. */
export function deliveryProblem(run: AgencyRun): string | null {
  if (run.status === 'failed') return 'Delivery failed in the worker. Nothing was delivered.';
  if (run.status === 'cancelled') return 'The run was cancelled before delivery. Nothing was delivered.';
  return null;
}

interface Timing {
  intervalMs: number;
  maxReads: number;
}

const TEN_MINUTES: Timing = { intervalMs: 2000, maxReads: 300 };

/** Reads a run until `isSettled`, reports it once, and returns a stop function. */
export function followRun(
  runId: string,
  isSettled: (run: AgencyRun) => boolean,
  onSettled: (run: AgencyRun) => void,
  { intervalMs, maxReads }: Timing = TEN_MINUTES
): () => void {
  let active = true;
  let reads = 0;
  const readOnce = async (): Promise<AgencyRun | null> => {
    try {
      return await getAgencyRun(runId);
    } catch (err: unknown) {
      getLogger().error('Failed to read a queued run', { err, runId });
      return null;
    }
  };
  const tick = async () => {
    reads += 1;
    const run = await readOnce();
    if (!active) return;
    if (run && isSettled(run)) return onSettled(run);
    if (reads < maxReads) timer = setTimeout(tick, intervalMs);
    else getLogger().warn('Gave up waiting for a queued run', { runId });
  };
  let timer = setTimeout(tick, intervalMs);
  return () => {
    active = false;
    clearTimeout(timer);
  };
}

/** followRun for components: every follower stops when the component goes away. */
export function useRunFollower(): typeof followRun {
  const stops = useRef(new Set<() => void>());
  useEffect(() => {
    const running = stops.current;
    return () => running.forEach((stop) => stop());
  }, []);
  return useCallback((...args: Parameters<typeof followRun>) => {
    const stop = followRun(...args);
    stops.current.add(stop);
    return stop;
  }, []);
}
