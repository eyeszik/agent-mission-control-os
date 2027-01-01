import { RepairDetailSchema, RepairQueueSchema, type RepairDetail, type RepairQueue } from '@amc/shared';
import { apiFetch } from './client';

// Read only. A decision goes through lib/api/approvals.ts, like every other approval.
const path = (projectId: string): string => `/projects/${encodeURIComponent(projectId)}/repairs`;

export function getRepairs(projectId: string): Promise<RepairQueue> {
  return apiFetch(path(projectId), { method: 'GET' }, RepairQueueSchema);
}

export function getRepair(projectId: string, jobId: string): Promise<RepairDetail> {
  return apiFetch(`${path(projectId)}/${encodeURIComponent(jobId)}`, { method: 'GET' }, RepairDetailSchema);
}
