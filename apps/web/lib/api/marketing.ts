import {
  MarketingBriefCreatedSchema,
  MarketingBriefDetailSchema,
  MarketingBriefListSchema,
  MarketingCatalogSchema,
  MarketingRouteSchema,
} from '@amc/shared';
import { apiFetch } from './client';

// Tenant, project access and the approved identity are resolved by the server;
// these calls only name the project, the objective and (optionally) a brand.
const base = (projectId: string) => `/projects/${encodeURIComponent(projectId)}/marketing`;
const post = (body: unknown) => ({ method: 'POST', body: JSON.stringify(body) });

export interface MethodRequest { objective: string; role_id: string; brand_id?: string }

export const getMethodCatalog = (projectId: string) =>
  apiFetch(`${base(projectId)}/methods`, { method: 'GET' }, MarketingCatalogSchema);
export const previewMethods = (projectId: string, request: MethodRequest) =>
  apiFetch(`${base(projectId)}/route`, post(request), MarketingRouteSchema);
export const createMethodBrief = (projectId: string, request: MethodRequest) =>
  apiFetch(`${base(projectId)}/briefs`, post(request), MarketingBriefCreatedSchema);
export const listMethodBriefs = (projectId: string) =>
  apiFetch(`${base(projectId)}/briefs`, { method: 'GET' }, MarketingBriefListSchema);
export const getMethodBrief = (projectId: string, artifactId: string) =>
  apiFetch(`${base(projectId)}/briefs/${encodeURIComponent(artifactId)}`, { method: 'GET' }, MarketingBriefDetailSchema);
