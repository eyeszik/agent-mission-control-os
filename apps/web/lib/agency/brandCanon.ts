import type { MemoryRecord } from '@amc/shared';

/** What missions render from (services/langgraph/agency/intake/runner.py, BRAND_SUBJECT). */
export const BRAND_SUBJECT = 'brand.identity';
export const PALETTE_KEYS = ['primary', 'secondary', 'surface', 'text'] as const;
export type Palette = Record<(typeof PALETTE_KEYS)[number], string>;
export interface BrandIdentity { memoryId: string; name: string; palette: Palette; by: string }

const HEX = /^#[0-9a-fA-F]{6}$/;
export const isHex = (value: unknown): value is string => typeof value === 'string' && HEX.test(value);

function identityOf(record: MemoryRecord): BrandIdentity | null {
  const { brand_name: name, palette } = record.body as { brand_name?: unknown; palette?: unknown };
  if (typeof name !== 'string' || typeof palette !== 'object' || palette === null) return null;
  const colours = palette as Record<string, unknown>;
  if (!PALETTE_KEYS.every((key) => isHex(colours[key]))) return null;
  return { memoryId: record.memory_id, name, palette: colours as Palette, by: record.created_by };
}

/** The confirmed brand, and the newest proposal still waiting for someone to confirm it. */
export function brandCanon(records: readonly MemoryRecord[]): { confirmed: BrandIdentity | null; waiting: BrandIdentity | null } {
  const ours = records.filter((r) => r.subject_key === BRAND_SUBJECT && r.project_id);
  const newest = (matching: MemoryRecord[]): BrandIdentity | null =>
    [...matching].sort((a, b) => b.created_at.localeCompare(a.created_at)).map(identityOf).find((found) => found !== null) ?? null;
  return {
    confirmed: newest(ours.filter((r) => r.authority === 'BRAND_CANON' && r.status === 'ACTIVE')),
    waiting: newest(ours.filter((r) => r.scope === 'M2_PROJECT' && r.authority === 'WORKING_CONTEXT' && (r.status === 'ACTIVE' || r.status === 'QUARANTINED'))),
  };
}
