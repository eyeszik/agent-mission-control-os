import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import {
  MarketingBriefCreatedSchema,
  MarketingBriefDetailSchema,
  MarketingBriefListSchema,
  MarketingCatalogSchema,
  MarketingRouteSchema,
} from '../src/schemas/marketingMethods';

// Recorded from the real API by services/langgraph/tests/test_marketing_contracts.py.
const fixture = JSON.parse(readFileSync(join(__dirname, 'fixtures', 'marketing-methods.json'), 'utf-8'));

describe('marketing method Zod twin parses real backend responses', () => {
  it.each([
    ['catalog', MarketingCatalogSchema],
    ['route', MarketingRouteSchema],
    ['created', MarketingBriefCreatedSchema],
    ['list', MarketingBriefListSchema],
    ['detail', MarketingBriefDetailSchema],
  ] as const)('%s', (name, schema) => {
    expect(() => schema.parse(fixture[name])).not.toThrow();
  });

  it('rejects an authority upgrade on a stored brief', () => {
    const upgraded = { ...fixture.detail, brief: { ...fixture.detail.brief, authority: 'APPROVED' } };
    expect(MarketingBriefDetailSchema.safeParse(upgraded).success).toBe(false);
  });
});
