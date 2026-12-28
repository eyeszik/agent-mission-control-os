import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { MissionPreviewSchema, SavedBriefSchema } from '@amc/shared';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { BriefWork, FrameworkProposal, HandoffSummary } from '../components/agency/views/BriefHandoff';
import { detailsFrom, draftFrom, formFrom, savedFor, sameWork } from '../lib/agency/brief';
import { linkBriefWork, saveBrief } from '../lib/api/agencyOs';

const recorded = JSON.parse(readFileSync(join(__dirname, '../../../packages/shared/tests/fixtures/ace12.json'), 'utf-8'));
const preview = MissionPreviewSchema.parse(recorded.brief_preview);
const saved = SavedBriefSchema.parse(recorded.saved_brief);

const linked = SavedBriefSchema.parse(recorded.linked_brief);

const detailsFormEmpty = { business_name: '', url: '', description: '', objectives: '', constraints: '' };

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

  it('keeps typed details in the draft, and reads drafts written before details were kept', () => {
    const draft = { text: 'Build a website', savedAt: 5, form: formFrom(saved), base: { request: 'Build a website', version: 2 } };
    expect(draftFrom(JSON.stringify(draft))).toEqual(draft);
    expect(draftFrom('{"text":"Old","savedAt":1}')).toEqual({ text: 'Old', savedAt: 1, form: detailsFormEmpty, base: null });
    expect(draftFrom('{')).toBeNull();
    expect(draftFrom(null)).toBeNull();
    expect(sameWork(draft, { text: draft.text, form: { ...draft.form } })).toBe(true);
    expect(sameWork(draft, { ...draft, form: { ...draft.form, url: 'https://example.com/' } })).toBe(false);
  });

  const work = (change: object) => renderToStaticMarkup(
    <BriefWork projectId="p1" saved={{ ...linked, work: linked.work.map((w) => ({ ...w, ...change })) }} onChanged={() => undefined} />);

  it('shows linked work with its own approval, and never calls it approved because it is linked', () => {
    expect(work({})).toContain('not approved');
    expect(work({})).not.toContain('Link version');
    expect(work({ approval: 'approved', deliverable: true })).toContain('approved and ready to deliver');
    expect(work({ label: '<img src=x>' })).not.toContain('<img');
  });

  it('asks for another look when the file or the brief changed, and offers only a version that exists', () => {
    const newer = work({ state: 'NEWER_VERSION', current_version: 2 });
    expect(newer).toContain('version 2 is not approved');
    expect(newer).toContain('Link version 2');
    expect(work({ state: 'BRIEF_CHANGED' })).toContain('The brief changed after this was linked');
    for (const state of ['OUT_OF_DATE', 'MISSING']) expect(work({ state, current_version: null })).not.toContain('Link version');
  });

  it('offers unlinked work of the same kind, and links exactly the versions on screen', async () => {
    const html = renderToStaticMarkup(<BriefWork projectId="p1" saved={{ ...linked, work: [] }} onChanged={() => undefined} />);
    expect(html).toContain('Nothing is linked yet.');
    expect(html).toContain('Link to this brief');
    let sent: { url: string; body: unknown } | undefined;
    vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
      sent = { url: String(url), body: JSON.parse(String(init.body)) };
      return new Response(JSON.stringify({ brief: recorded.linked_brief }), { status: 200, headers: { 'Content-Type': 'application/json' } });
    });
    const link = { artifact_id: 'a1', version: 3, brief_version: 2, linked: true };
    await linkBriefWork('p1', 'b1', link, 'key-2');
    expect(sent?.url).toMatch(/\/agency-os\/projects\/p1\/briefs\/b1\/work$/);
    expect(sent?.body).toEqual(link);
  });

  it('saves to the project route with the caller\'s key, so a repeated click is safe', async () => {
    const sent: { url: string; init: RequestInit }[] = [];
    vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
      sent.push({ url: String(url), init });
      return new Response(JSON.stringify({ brief: recorded.saved_brief }), { status: 201, headers: { 'Content-Type': 'application/json' } });
    });
    await saveBrief('p1', 'Build a website', {}, 3, 'key-1');
    expect(JSON.parse(String(sent[0].init.body)).expected_version).toBe(3);
    expect(sent[0].url).toMatch(/\/agency-os\/projects\/p1\/briefs$/);
    expect(new Headers(sent[0].init.headers).get('Idempotency-Key')).toBe('key-1');
  });
});
