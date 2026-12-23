import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { MissionPreviewSchema, SavedBriefSchema } from '@amc/shared';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { FrameworkProposal, HandoffSummary } from '../components/agency/views/BriefHandoff';
import { detailsFrom, formFrom, savedFor } from '../lib/agency/brief';
import { saveBrief } from '../lib/api/agencyOs';

const recorded = JSON.parse(readFileSync(join(__dirname, '../../../packages/shared/tests/fixtures/ace12.json'), 'utf-8'));
const preview = MissionPreviewSchema.parse(recorded.brief_preview);
const saved = SavedBriefSchema.parse(recorded.saved_brief);

afterEach(() => vi.unstubAllGlobals());

describe('a brief handed to the part of the agency that produces it', () => {
  it('shows the owner, what is missing and what else was asked for', () => {
    if (!preview.handoff) throw new Error('fixture has no handoff');
    const html = renderToStaticMarkup(<HandoffSummary handoff={preview.handoff} />);
    expect(html).toContain('Website Production');
    expect(html).toContain('no brand yet');
    expect(html).toContain('Also asked for: raster image');
    expect(html).toContain('PUBLISH: mentioned in the brief, not authorized by it');
  });

  it('offers framework decisions only on a saved brief, for tasks nobody has decided', () => {
    if (!saved.handoff) throw new Error('fixture has no handoff');
    const rows = saved.handoff.framework.map((r, i) => (i === 0 ? { ...r, undecided: 0 } : r));
    const html = renderToStaticMarkup(<FrameworkProposal planId="afp-1" rows={rows} onDecided={() => undefined} />);
    expect(html).toContain('Every task is decided');
    expect(html.match(/<button/g)?.length).toBe(rows.length - 1);
    expect(renderToStaticMarkup(<FrameworkProposal planId={null} rows={rows} onDecided={() => undefined} />)).toContain('Start the Operating Framework');
  });

  it('turns the form into stated facts and back, so an edit never loses earlier details', () => {
    const form = { business_name: ' Halden ', url: '', description: '', objectives: 'More visits\n\n Book a class ', constraints: '' };
    const details = detailsFrom(form);
    expect(details).toEqual({ business_name: 'Halden', objectives: ['More visits', 'Book a class'], constraints: [] });
    expect(formFrom(saved).business_name).toBe('Contract (fictional)');
    expect(savedFor([saved], String(saved.request))).toBe(saved);
    expect(savedFor([saved], 'Another brief')).toBeNull();
  });

  it('saves to the project route with the caller\'s key, so a repeated click is safe', async () => {
    const sent: { url: string; init: RequestInit }[] = [];
    vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
      sent.push({ url: String(url), init });
      return new Response(JSON.stringify({ brief: recorded.saved_brief }), { status: 201, headers: { 'Content-Type': 'application/json' } });
    });
    await saveBrief('p1', 'Build a website', {}, 'key-1');
    expect(sent[0].url).toMatch(/\/agency-os\/projects\/p1\/briefs$/);
    expect(new Headers(sent[0].init.headers).get('Idempotency-Key')).toBe('key-1');
  });
});
