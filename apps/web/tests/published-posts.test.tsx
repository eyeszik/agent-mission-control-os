import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { PublishedPostSchema } from '@amc/shared';
import { PublishedPostsList, describePost, describeWithdrawal } from '../components/mission-control/PublishedPostsList';
import { withdrawPost, type PublishedPost } from '../lib/api/projects';

const fixture = JSON.parse(readFileSync(join(__dirname, '../../../packages/shared/tests/fixtures/project-os.json'), 'utf-8'));
const stillUp = PublishedPostSchema.parse(fixture.PublishedPost);
const live: PublishedPost = { ...stillUp, error: null, withdraw_block: null };
const dryRun: PublishedPost = { ...live, attempt_id: 'pa2', mode: 'DRY_RUN', public: false };
const render = (posts: PublishedPost[]) => renderToStaticMarkup(<PublishedPostsList posts={posts} onWithdraw={async () => undefined} />);

afterEach(() => vi.unstubAllGlobals());

describe('published posts', () => {
  it('says what is public, and never that a dry run was', () => {
    expect(describePost(live)).toBe('Public');
    expect(describePost(dryRun)).toBe('Dry run: nothing is public');
    expect(render([live, dryRun])).toContain('1 public now.');
    expect(render([live, { ...live, attempt_id: 'pa3', state: 'WITHDRAWAL_UNCERTAIN' }])).toContain('1 public now, 1 not confirmed.');
    expect(render([dryRun])).toContain('Nothing is public.');
  });

  it('tells withdrawing, withdrawn, still public and unknown apart', () => {
    const texts = [
      describePost({ ...live, state: 'WITHDRAWING' }),
      describePost({ ...live, state: 'WITHDRAWN', public: false }),
      describePost(stillUp),
      describePost({ ...live, state: 'WITHDRAWAL_UNCERTAIN' }),
    ];
    expect(new Set(texts).size).toBe(4);
    expect(texts[2]).toContain('Still public');
    expect(texts[3]).toContain('may still be public');
  });

  it('names the channel before confirming, and says when nothing was public', () => {
    expect(describeWithdrawal(live)).toContain('from linkedin');
    expect(describeWithdrawal(dryRun)).toContain('Nothing was public');
    expect(render([live])).toContain('aria-label="Withdraw Fresh from linkedin"');
  });

  it('offers no withdrawal where the channel cannot do it, and says why', () => {
    const html = render([stillUp]);
    expect(html).toContain('cannot take posts down from here');
    expect(html).not.toContain('<button');
    expect(render([{ ...live, state: 'WITHDRAWN', public: false, withdraw_block: 'ALREADY_WITHDRAWN' }])).not.toContain('<button');
  });

  it('sends the reason and the state the operator was shown', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ post: { ...live, state: 'WITHDRAWN', public: false } }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
    vi.stubGlobal('fetch', fetchMock);
    const result = await withdrawPost('p1', 'pa1', { reason: 'wrong price', expectedState: 'VERIFIED' });
    expect(result.post.state).toBe('WITHDRAWN');
    expect(String(fetchMock.mock.calls[0][0])).toContain('/projects/p1/publications/pa1/withdraw');
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ reason: 'wrong price', expected_state: 'VERIFIED' });
  });
});
