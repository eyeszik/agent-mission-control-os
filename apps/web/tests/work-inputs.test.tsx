import type { KnowledgeCapsuleMeta } from '@amc/shared';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { QuestionList, SourceReview } from '../components/agency/views/ResearchCard';
import { labelOf, toneOf } from '../lib/agency/status';
import { EMPTY_PLAN, planText, refusal, reviewed } from '../lib/agency/work';
import { addSource, saveDocument } from '../lib/api/research';

const source: KnowledgeCapsuleMeta = {
  item_id: `kn-${'a'.repeat(20)}`, tenant_id: 't', project_id: 'p1', domain: 'business', source_uri: 'https://example.com/report',
  rights_class: 'LICENSED', stage: 'REVIEW', status: 'AWAITING_REVIEW', evidence_score: 0.6, rejection_reasons: [], content_hash: 'b'.repeat(64),
  claims: [{ text: 'Studios compare prices before they choose.', observed_date: null, corroborating_sources: [], contradicted_by: [] }],
  fetched_at: null, created_at: '2026-12-25T00:00:00Z', updated_at: '2026-12-25T00:00:00Z',
};

afterEach(() => vi.unstubAllGlobals());

describe('research and automation work recorded on Projects', () => {
  it('writes an unanswered part of the plan down as open', () => {
    const text = planText({ ...EMPTY_PLAN, trigger: 'An invoice is late', steps: 'Draft a reminder' });
    expect(text).toContain('What starts it\nAn invoice is late');
    expect(text).toContain('Who approves what\nNot decided yet');
  });

  it('says why a source was refused', () => {
    expect(refusal(['NO_EXTRACTABLE_CLAIMS'])).toContain('full sentence');
    expect(refusal(['INJECTION:ignore previous'])).not.toContain('INJECTION');
  });

  it('tells the reviewer when an accepted source is too weak to answer alone', () => {
    expect(reviewed(true, 0.6, 0.6)).toBe('Source accepted');
    expect(reviewed(true, 0.4, 0.6)).toContain('Add a second source');
    expect(reviewed(false, 0.9, 0.6)).toBe('Source rejected');
  });

  it('shows a source to everyone and lets only an approver decide on it', () => {
    const render = (canReview: boolean) => renderToStaticMarkup(<SourceReview sources={[source]} canReview={canReview} busy={false} onReview={() => undefined} />);
    expect(render(true).match(/<button/g)).toHaveLength(2);
    expect(render(true)).toContain('Someone else must accept one you added.');
    expect(render(false)).toContain('Studios compare prices');
    expect(render(false)).not.toContain('<button');
  });

  it('never presents an unverified source as an answer', () => {
    expect(labelOf('PROVISIONAL')).toBe('Source not verified yet');
    expect([toneOf('PROVISIONAL'), toneOf('SUPPORTED')]).toEqual(['warning', 'success']);
    expect(renderToStaticMarkup(<QuestionList questions={[]} />)).toContain('No research questions yet');
  });

  it('adds a version to a document the person has seen instead of creating it again', async () => {
    const sent: { url: string; body: unknown }[] = [];
    vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
      sent.push({ url: String(url), body: JSON.parse(String(init.body)) });
      return new Response('{}', { status: 201, headers: { 'Content-Type': 'application/json' } });
    });
    expect(await saveDocument('p1', 'automation_spec', 'New', { artifact_id: 'art-1', version: 2 })).toBe(3);
    expect(sent[0].url).toMatch(/\/projects\/p1\/artifacts\/art-1\/revisions$/);
    expect(sent[0].body).toEqual({ expected_version: 2, content_text: 'New' });
  });

  it('sends a source as supplied by a person, for one question', async () => {
    const sent: { url: string; body: Record<string, unknown> }[] = [];
    vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
      sent.push({ url: String(url), body: JSON.parse(String(init.body)) as Record<string, unknown> });
      return new Response(JSON.stringify({ item: source, receipt: {}, linked_question: null }), { status: 201, headers: { 'Content-Type': 'application/json' } });
    });
    const made = await addSource('p1', { questionId: 'q1', area: 'business', uri: source.source_uri, text: 'x', rights: 'LICENSED', published: '' });
    expect(made.status).toBe('AWAITING_REVIEW');
    expect(sent[0].url).toMatch(/\/projects\/p1\/research\/sources$/);
    expect(sent[0].body).toMatchObject({ method: 'IMPORTED', question_id: 'q1', published_at: null });
  });
});
