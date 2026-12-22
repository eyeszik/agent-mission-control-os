import { useCallback } from 'react';
import type { AgencyRun, AgentRun } from '@amc/shared';
import { useApprovalStore } from '../../lib/stores/approvalStore';
import { useArtifactStore } from '../../lib/stores/artifactStore';
import { useNodeStatusStore } from '../../lib/stores/nodeStatusStore';
import { useRunStore } from '../../lib/stores/runStore';

const STORE_STATUS: Record<AgencyRun['status'], AgentRun['status']> = {
  queued: 'queued',
  running: 'running',
  needs_approval: 'needs_approval',
  delivering: 'running',
  completed: 'completed',
  rejected: 'cancelled',
  failed: 'failed',
  cancelled: 'cancelled',
};

// The stages before delivery are only known to have run once a result exists.
const STAGES_RAN: ReadonlySet<AgencyRun['status']> = new Set(['needs_approval', 'delivering', 'completed']);

/** Puts a run into the stores: the submit answer, and later a queued run's result. */
export function useShowRun() {
  const upsertRun = useRunStore((state) => state.upsertRun);
  const addArtifact = useArtifactStore((state) => state.addArtifact);
  const upsertApproval = useApprovalStore((state) => state.upsertApproval);
  const updateNodeStatus = useNodeStatusStore((state) => state.updateNodeStatus);

  return useCallback((run: AgencyRun, projectId: string) => {
    upsertRun({
      id: run.run_id,
      tenant_id: 'tenant_1',
      project_id: run.project_id ?? projectId,
      status: STORE_STATUS[run.status],
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
      metadata: { proof: run.proof ?? null },
    });
    for (const stage of STAGES_RAN.has(run.status) ? run.stages ?? [] : []) {
      if (stage === 'delivery') break;
      updateNodeStatus(run.run_id, stage, 'completed');
    }
    if (run.campaign_package) {
      addArtifact(run.run_id, {
        id: crypto.randomUUID(),
        run_id: run.run_id,
        node_id: 'campaign_assembly',
        type: 'spec',
        content: JSON.stringify(run.campaign_package, null, 2),
        created_at: new Date().toISOString(),
      });
    }
    // A run read back lists its approvals; only the submit answer names the pending one.
    const pending = run.pending_approval ?? run.approvals?.find((approval) => approval.status === 'pending');
    if (pending) upsertApproval(pending);
  }, [upsertRun, addArtifact, upsertApproval, updateNodeStatus]);
}
