import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ChannelEligibilitySchema } from '@amc/shared';
import { LiveEligibilityList, describeEligibility } from '../components/mission-control/LiveEligibilityList';
import { getPublications } from '../lib/api/projects';

const fixture = JSON.parse(readFileSync(join(__dirname, '../../../packages/shared/tests/fixtures/project-os.json'), 'utf-8'));
const blocked = ChannelEligibilitySchema.parse(fixture.ChannelEligibility);

afterEach(() => vi.unstubAllGlobals());

describe('live publishing eligibility', () => {
  it('names only what is still missing', () => {
    expect(describeEligibility(blocked)).toBe('Cannot publish live: no publishing provider');
    expect(describeEligibility({ ...blocked, eligible: true })).toBe('Can publish live');
  });

  it('lists each channel, and nothing when there is no content', () => {
    expect(renderToStaticMarkup(<LiveEligibilityList channels={[blocked]} />)).toContain('linkedin');
    expect(renderToStaticMarkup(<LiveEligibilityList channels={[]} />)).toBe('');
  });

  it('reads it from the publications route', async () => {
    const body = { capabilities: {}, attempts: [], posts: [], live_eligibility: [blocked] };
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } }));
    vi.stubGlobal('fetch', fetchMock);
    expect((await getPublications('p1')).live_eligibility).toEqual([blocked]);
    expect(String(fetchMock.mock.calls[0][0])).toContain('/projects/p1/publications');
  });
});
