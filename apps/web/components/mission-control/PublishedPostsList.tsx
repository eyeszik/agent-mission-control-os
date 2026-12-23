"use client";

import { useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent } from 'react';
import type { PublishedPost } from '../../lib/api/projects';

const BLOCKS: Record<string, string> = {
  REMOVAL_NOT_SUPPORTED: 'This channel cannot take posts down from here. Remove it on the channel itself.',
  PROVIDER_UNAVAILABLE: 'The connection that published this is not available, so it cannot be withdrawn from here.',
  OUTCOME_UNKNOWN: 'It is not known yet whether this was published. That has to be settled first.',
  NO_EXTERNAL_REF: 'The channel gave no reference for this post, so it cannot be withdrawn from here.',
};

/** Only a read-back counts: a post is never called withdrawn because the channel said it removed it. */
export function describePost(post: PublishedPost): string {
  const dryRun = post.mode !== 'LIVE';
  if (post.state === 'WITHDRAWN') return dryRun ? 'Withdrawn (dry run, nothing was public)' : 'Withdrawn: no longer found on the channel';
  if (post.state === 'WITHDRAWING') return 'Withdrawing: waiting for the channel to confirm';
  if (post.state === 'WITHDRAWAL_UNCERTAIN') return 'Withdrawal unknown: the channel could not be checked, so the post may still be public';
  if (post.state === 'UNCERTAIN') return 'Not known yet whether this was published';
  if (post.error === 'WITHDRAWAL_STILL_PUBLIC') return dryRun ? 'The test record is still there after the withdrawal' : 'Still public: the withdrawal did not take it down';
  return dryRun ? 'Dry run: nothing is public' : 'Public';
}

/** Said before anyone confirms, and always naming the channel. */
export function describeWithdrawal(post: PublishedPost): string {
  if (post.mode !== 'LIVE') return `This was a dry run for ${post.channel}. Nothing was public; only the test record is removed.`;
  return `This takes “${post.title}” down from ${post.channel}. Publishing it again needs a new version and a new approval.`;
}

const BUTTON = 'px-1.5 py-0.5 rounded-sm border border-zinc-700 text-zinc-300 hover:text-zinc-100 disabled:opacity-40';

/** A post nobody could check is counted apart: it may be public, and it may not. */
export function describePublic(posts: PublishedPost[]): string {
  const visible = posts.filter((post) => post.public);
  if (visible.length === 0) return 'Nothing is public.';
  const confirmed = visible.filter((post) => post.state === 'VERIFIED').length;
  const unknown = visible.length - confirmed;
  return unknown === 0 ? `${confirmed} public now.` : `${confirmed} public now, ${unknown} not confirmed.`;
}

type Withdraw = (post: PublishedPost, reason: string) => Promise<void>;

function WithdrawForm({ post, onWithdraw, onClose }: { post: PublishedPost; onWithdraw: Withdraw; onClose: () => void }) {
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const field = useRef<HTMLTextAreaElement>(null);
  const id = useId();
  useEffect(() => field.current?.focus(), []);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    try {
      await onWithdraw(post, reason.trim());
    } finally {
      onClose();
    }
  };
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === 'Escape' && !busy) onClose();
  };

  return (
    <form onSubmit={(event) => void submit(event)} onKeyDown={onKeyDown} aria-label={`Withdraw ${post.title} from ${post.channel}`} className="flex flex-col gap-1 border border-zinc-700 rounded-sm p-2">
      <p id={`${id}-effect`} className="text-zinc-200 break-words">{describeWithdrawal(post)}</p>
      <label htmlFor={`${id}-reason`} className="text-zinc-400">Reason (required)</label>
      <textarea ref={field} id={`${id}-reason`} required minLength={3} maxLength={500} rows={2} value={reason} disabled={busy}
        aria-describedby={`${id}-effect`} onChange={(event) => setReason(event.target.value)}
        className="bg-zinc-900 border border-zinc-700 rounded-sm px-1 text-zinc-200" />
      <div className="flex flex-wrap gap-1">
        <button type="submit" disabled={busy || reason.trim().length < 3} className={BUTTON}>{busy ? 'Withdrawing…' : `Withdraw from ${post.channel}`}</button>
        <button type="button" disabled={busy} onClick={onClose} className={BUTTON}>Keep it</button>
      </div>
    </form>
  );
}

function PostRow({ post, onWithdraw }: { post: PublishedPost; onWithdraw: Withdraw }) {
  const [open, setOpen] = useState(false);
  const row = useRef<HTMLLIElement>(null);
  const attention = post.state === 'WITHDRAWAL_UNCERTAIN' || post.error === 'WITHDRAWAL_STILL_PUBLIC';
  const blocked = post.withdraw_block ? BLOCKS[post.withdraw_block] : null;
  // The form replaces the button that opened it, so focus returns to the row, which reads out the new state.
  const close = () => {
    setOpen(false);
    row.current?.focus();
  };
  return (
    <li ref={row} tabIndex={-1} className="text-xs border-b border-zinc-800/40 py-1.5 last:border-0 flex flex-col gap-1">
      <div className="flex justify-between gap-2">
        <span className="text-zinc-200 truncate">{post.title}</span>
        <span className="font-mono text-zinc-400 shrink-0">{post.channel}</span>
      </div>
      <p role="status" className={attention ? 'text-amber-300 break-words' : 'text-zinc-400'}>{describePost(post)}</p>
      {blocked && <p className="text-zinc-400 break-words">{blocked}</p>}
      {open && <WithdrawForm post={post} onWithdraw={onWithdraw} onClose={close} />}
      {!open && !post.withdraw_block && (
        <button type="button" aria-label={`Withdraw ${post.title} from ${post.channel}`} onClick={() => setOpen(true)} className={`${BUTTON} self-start`}>
          {post.state === 'WITHDRAWAL_UNCERTAIN' ? 'Check and withdraw again' : 'Withdraw'}
        </button>
      )}
    </li>
  );
}

export function PublishedPostsList({ posts, onWithdraw }: { posts: PublishedPost[]; onWithdraw: Withdraw }) {
  if (posts.length === 0) return null;
  return (
    <section aria-label="Published posts">
      <h3 className="text-xs text-zinc-500">Published posts</h3>
      <p className="text-xs text-zinc-400">{describePublic(posts)}</p>
      <ul className="overflow-auto max-h-64">{posts.map((post) => <PostRow key={post.attempt_id} post={post} onWithdraw={onWithdraw} />)}</ul>
    </section>
  );
}
