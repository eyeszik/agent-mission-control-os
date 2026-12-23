"use client";

import { useCallback, useEffect, useMemo, useState } from 'react';
import { CONTENT_TRANSITIONS, type ContentItem, type ContentState } from '@amc/shared';
import {
  cancelScheduledJob,
  getCalendar,
  getCalendarEntries,
  getPublications,
  moveScheduledJob,
  transitionContentItem,
  withdrawPost,
  type CalendarEntry,
  type CalendarView,
  type ChannelEligibility,
  type PublishedPost,
} from '../../lib/api/projects';
import { useProjectStore } from '../../lib/stores/projectStore';
import { LiveEligibilityList } from './LiveEligibilityList';
import { PublishedPostsList } from './PublishedPostsList';
import { ScheduledWorkList } from './ScheduledWorkList';

// Operator actions only. Publication states (DUE → VERIFIED) are entered by
// the scheduler and the publication worker, never by a button.
const OPERATOR_TARGETS: ContentState[] = ['PLANNED', 'IN_PRODUCTION', 'REVIEW', 'APPROVED', 'READY', 'ARCHIVED'];

function ItemRow({ item, onMove }: { item: ContentItem; onMove: (item: ContentItem, target: ContentState) => void }) {
  // ⚡ Bolt: Removed .filter().map() chain to prevent intermediate array allocation on every render
  const hasTargets = CONTENT_TRANSITIONS[item.state].some((target) => OPERATOR_TARGETS.includes(target));
  return (
    <li className="text-xs border-b border-zinc-800/40 py-1.5 last:border-0 flex flex-col gap-1">
      <div className="flex justify-between gap-2">
        <span className="text-zinc-200 truncate">{item.title}</span>
        <span className="font-mono text-zinc-400 shrink-0">{item.state} · v{item.version}</span>
      </div>
      {hasTargets && (
        <div className="flex flex-wrap gap-1">
          {CONTENT_TRANSITIONS[item.state].map((target) => {
            if (!OPERATOR_TARGETS.includes(target)) return null;
            return (
              <button key={target} type="button" onClick={() => onMove(item, target)}
                className="px-1.5 py-0.5 rounded-sm border border-zinc-700 text-zinc-300 hover:text-zinc-100">
                → {target}
              </button>
            );
          })}
        </div>
      )}
    </li>
  );
}

export function ContentCalendarPanel() {
  const projectId = useProjectStore((state) => state.activeProjectId);
  const [view, setView] = useState<CalendarView | null>(null);
  const [entries, setEntries] = useState<{ entries: CalendarEntry[]; truncated: boolean }>({ entries: [], truncated: false });
  const [channels, setChannels] = useState<ChannelEligibility[]>([]);
  const [posts, setPosts] = useState<PublishedPost[]>([]);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    if (!projectId) {
      setView(null);
      return;
    }
    try {
      const [calendar, scheduled, live] = await Promise.all([getCalendar(projectId), getCalendarEntries(projectId), getPublications(projectId)]);
      setView(calendar);
      setEntries(scheduled);
      setChannels(live.live_eligibility);
      setPosts(live.posts);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not load calendar');
    }
  }, [projectId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // ⚡ Bolt: upcoming window computed once per payload.
  // ⚡ Bolt: Derived counts precomputed to eliminate intermediate array allocations inside the component render loop.
  const upcomingCount = useMemo(() => {
    const now = Date.now();
    const horizon = now + 14 * 24 * 3600 * 1000;
    return (view?.slots ?? []).reduce((count, slot) => {
      const at = Date.parse(slot.scheduled_for);
      if (at >= now && at < horizon && slot.state !== 'cancelled') {
         return count + 1;
      }
      return count;
    }, 0);
  }, [view]);

  // Counted from readiness, so it always agrees with the reasons listed below it.
  const blockedCount = useMemo(() => entries.entries.reduce((count, entry) => count + (entry.readiness === 'BLOCKED' ? 1 : 0), 0), [entries]);

  // Approval separation of duties, lifecycle guards and stale edits surface as the server's own message.
  const run = async (action: Promise<unknown>, fallback: string) => {
    try {
      await action;
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : fallback);
    }
  };

  if (!projectId) return null;
  const onMove = (item: ContentItem, target: ContentState) =>
    void run(transitionContentItem(projectId, item.content_item_id, target, item.version), 'Transition refused');
  const onReschedule = (entry: CalendarEntry, scheduledFor: string) =>
    void run(moveScheduledJob(projectId, entry.job_id, { expectedDueAt: entry.due_at, scheduledFor }), 'Move refused');
  const onWithdraw = (post: PublishedPost, reason: string) =>
    run(withdrawPost(projectId, post.attempt_id, { reason, expectedState: post.state }), 'Withdrawal refused');
  const onCancel = (entry: CalendarEntry) => void run(cancelScheduledJob(projectId, entry.job_id), 'Cancel refused');
  return (
    <section aria-labelledby="content-calendar-heading" className="bg-zinc-900/40 border border-zinc-800/60 rounded-xl p-3 flex flex-col gap-3 min-h-0">
      <h2 id="content-calendar-heading" className="text-xs font-mono text-zinc-500 uppercase tracking-wider">Content &amp; Calendar</h2>
      {error && <p role="alert" className="text-xs text-rose-300">{error}</p>}
      <div className="grid grid-cols-2 gap-2 text-xs">
        <div><p className="text-zinc-500">Next 14 days</p><p className="text-zinc-100 font-mono">{upcomingCount} slots</p></div>
        <div><p className="text-zinc-500">Blocked work</p><p className={`font-mono ${blockedCount ? 'text-amber-300' : 'text-zinc-100'}`}>{blockedCount}</p></div>
      </div>
      <ScheduledWorkList entries={entries.entries} truncated={entries.truncated} onReschedule={onReschedule} onCancel={onCancel} />
      <PublishedPostsList posts={posts} onWithdraw={onWithdraw} />
      <LiveEligibilityList channels={channels} />
      <ul className="overflow-auto max-h-64">{(view?.items ?? []).map((item) => <ItemRow key={item.content_item_id} item={item} onMove={onMove} />)}</ul>
    </section>
  );
}
