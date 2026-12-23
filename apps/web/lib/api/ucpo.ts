import {
  BrandSiteResponseSchema,
  UcpoBuildTickSchema,
  UcpoCapabilitiesSchema,
  UcpoCompileResponseSchema,
  UcpoInheritanceSchema,
  UcpoSiteListSchema,
  UcpoSiteViewSchema,
  UcpoTraceSchema,
  type BrandSiteRequest,
  type BrandSiteResponse,
  type UcpoCapabilities,
  type UcpoCompileResponse,
  type UcpoInheritance,
  type UcpoSiteView,
  type UcpoTrace,
  type UcpoWebsiteBrief,
} from '@amc/shared';
import { apiFetch } from './client';

// Website production line API (/ucpo). Responses are validated with the shared Zod twins.
// Compiling carries an Idempotency-Key; building runs one sandboxed durable tick. Nothing here deploys.

const idem = () => (typeof crypto !== 'undefined' && 'randomUUID' in crypto ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`);
const enc = encodeURIComponent;
const site = (projectId: string, siteId: string) => `/ucpo/projects/${enc(projectId)}/sites/${enc(siteId)}`;

export const getUcpoCapabilities = (): Promise<UcpoCapabilities> =>
  apiFetch('/ucpo/capabilities', { method: 'GET' }, UcpoCapabilitiesSchema);

export const listSites = (projectId: string) =>
  apiFetch(`/ucpo/projects/${enc(projectId)}/sites`, { method: 'GET' }, UcpoSiteListSchema).then((r) => r.sites);

export const compileSite = (projectId: string, siteId: string, brief: UcpoWebsiteBrief | unknown): Promise<UcpoCompileResponse> =>
  apiFetch(`/ucpo/projects/${enc(projectId)}/sites`, {
    method: 'POST', headers: { 'Idempotency-Key': idem() }, body: JSON.stringify({ site_id: siteId, brief }),
  }, UcpoCompileResponseSchema);

/** Makes a site from the brand version approved now. The mapping holds references to approved values, never copy. */
export const compileFromBrand = (projectId: string, request: BrandSiteRequest): Promise<BrandSiteResponse> =>
  apiFetch(`/ucpo/projects/${enc(projectId)}/sites/from-brand`, {
    method: 'POST', headers: { 'Idempotency-Key': idem() }, body: JSON.stringify(request),
  }, BrandSiteResponseSchema);

export const getSite = (projectId: string, siteId: string): Promise<UcpoSiteView> =>
  apiFetch(site(projectId, siteId), { method: 'GET' }, UcpoSiteViewSchema);

export const buildSite = (projectId: string, siteId: string) =>
  apiFetch(`${site(projectId, siteId)}/build`, { method: 'POST' }, UcpoBuildTickSchema);

/** Compares the stored site, its application and the brand's media with the approved brand. Read-only. */
export const getInheritance = (projectId: string, siteId: string): Promise<UcpoInheritance> =>
  apiFetch(`${site(projectId, siteId)}/inheritance`, { method: 'GET' }, UcpoInheritanceSchema);

export const traceRequirement = (projectId: string, siteId: string, reqId: string): Promise<UcpoTrace> =>
  apiFetch(`${site(projectId, siteId)}/trace/${enc(reqId)}`, { method: 'GET' }, UcpoTraceSchema);
