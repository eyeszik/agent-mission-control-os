"use client";

import type { MissionCell, MissionView, MissionWorkItem } from '@amc/shared';
import { getLifecycle, getMissionView } from '../../../lib/api/agencyOs';
import { CELL_WORDS, KIND_WORDS, needSummary, placeOf } from '../../../lib/agency/missionView';
import { useAgencyStore } from '../../../lib/stores/agencyStore';
import { Badge, Button, Card, Empty, ErrorNote, Skeleton, focusRing, useLoad } from '../ui';
import { StageStrip } from './StageStrip';

const COLUMNS: { key: 'asked' | 'allowed' | 'done' | 'checked'; label: string }[] = [
  { key: 'asked', label: 'Asked for' }, { key: 'allowed', label: 'Allowed' }, { key: 'done', label: 'Done' }, { key: 'checked', label: 'Checked' },
];

function CellText({ cell }: { cell: MissionCell }) {
  const words = CELL_WORDS[cell.state];
  return <div className="flex flex-col items-start gap-1"><Badge label={words.label} tone={words.tone} /><span className="text-xs text-fg">{cell.detail}</span></div>;
}

function OpenPlace({ section, projectId, subject }: { section: MissionWorkItem['section']; projectId: string; subject: string }) {
  const setSection = useAgencyStore((s) => s.setSection);
  const place = placeOf(section, projectId);
  if (place.kind === 'link') {
    return <a href={place.href} aria-label={`Open ${subject}`} className={`inline-flex min-h-9 items-center rounded-md border border-line-strong px-3 text-sm font-medium text-fg-strong ${focusRing}`}>Open</a>;
  }
  return <Button aria-label={`Open ${subject}`} onClick={() => setSection(place.section)}>Open</Button>;
}

function ItemOpen({ item, projectId }: { item: MissionWorkItem; projectId: string }) {
  const inspect = useAgencyStore((s) => s.inspect);
  if (item.kind === 'ACTION' && item.section !== 'approvals') {
    return <Button aria-label={`Open ${item.title}`} onClick={() => inspect({ kind: 'action', id: item.ref })}>Open</Button>;
  }
  return <OpenPlace section={item.section} projectId={projectId} subject={item.title} />;
}

export function WorkTable({ view }: { view: MissionView }) {
  return (
    <div role="region" aria-label="Work in this mission" tabIndex={0} className={`overflow-x-auto ${focusRing}`}>
      <table className="w-full min-w-[56rem] text-left text-sm">
        <thead>
          <tr className="border-b border-line text-xs text-fg">
            <th scope="col" className="py-2 pr-3">Work</th>
            {COLUMNS.map((c) => <th key={c.key} scope="col" className="py-2 pr-3">{c.label}</th>)}
            <th scope="col" className="py-2">Next</th>
          </tr>
        </thead>
        <tbody>
          {view.items.map((item) => (
            <tr key={`${item.kind}-${item.ref}`} className="border-b border-line align-top">
              <th scope="row" className="max-w-[16rem] break-words py-3 pr-3 font-medium text-fg-strong">
                <span className="text-xs font-normal text-fg">{KIND_WORDS[item.kind]}</span><br />{item.title}
              </th>
              {COLUMNS.map((c) => <td key={c.key} className="py-3 pr-3"><CellText cell={item[c.key]} /></td>)}
              <td className="py-3">
                <div className="flex flex-col items-start gap-2">
                  <span className="text-xs text-fg">{item.next ?? 'Nothing to do'}</span>
                  <ItemOpen item={item} projectId={view.project_id} />
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function History({ view }: { view: MissionView }) {
  return (
    <>
      <ol aria-label="History, newest first" className="flex flex-col divide-y divide-line">
        {view.history.map((e, i) => (
          <li key={`${e.at}-${i}`} className="flex flex-wrap items-baseline gap-x-3 gap-y-1 py-2 text-sm">
            <time dateTime={e.at} className="text-xs text-fg">{new Date(e.at).toLocaleString()}</time>
            <span className="font-medium text-fg-strong">{e.text}</span>
            {e.subject && <span className="min-w-0 break-words text-fg">{e.subject}</span>}
            {e.actor && <span className="text-xs text-fg">by {e.actor}</span>}
          </li>
        ))}
      </ol>
      {!view.history_complete && <p className="text-xs text-fg">Only the newest entries are shown. Older ones are kept.</p>}
    </>
  );
}

export function MissionStatusView() {
  const projectId = useAgencyStore((s) => s.projectId);
  const mission = useLoad(() => (projectId ? getMissionView(projectId) : Promise.resolve(null)), [projectId]);
  const lifecycle = useLoad(() => (projectId ? getLifecycle(projectId) : Promise.resolve(null)), [projectId]);
  if (!projectId) return <Card title="Mission status"><Empty title="No project selected">Create or pick a project to see its mission.</Empty></Card>;
  const view = mission.data;
  const reload = () => { mission.reload(); lifecycle.reload(); };
  return (
    <div className="flex flex-col gap-6">
      <Card id="mission-next" title="What to do next" actions={<Button onClick={reload} disabled={mission.loading}>Refresh</Button>}>
        {mission.error && <ErrorNote error={mission.error} onRetry={reload} />}
        {!view && !mission.error && <Skeleton lines={2} />}
        {view && (
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="min-w-0">
              <p className="text-sm font-medium text-fg-strong">{view.next_step?.text ?? 'Every stage has its evidence and nothing is waiting'}</p>
              {view.next_step?.subject && <p className="break-words text-sm text-fg">{view.next_step.subject}</p>}
              <p className="mt-1 text-xs text-fg">{needSummary(view.counts)}.</p>
            </div>
            {view.next_step && <OpenPlace section={view.next_step.section} projectId={projectId} subject="the next step" />}
          </div>
        )}
      </Card>
      <Card id="mission-stages" title="Stages" description="Each stage is complete only when its evidence exists.">
        {lifecycle.error && <ErrorNote error={lifecycle.error} />}
        {!lifecycle.data && !lifecycle.error && <Skeleton />}
        {lifecycle.data && <StageStrip stages={lifecycle.data.stages} />}
      </Card>
      <Card id="mission-work" title="All the work" description="What was asked for, what is allowed, what was done and what was checked. Anything that needs a person comes first.">
        {!view && !mission.error && <Skeleton lines={5} />}
        {view && view.items.length === 0 && <Empty title="No work yet">Start with a brief in Missions.</Empty>}
        {view && view.items.length > 0 && <WorkTable view={view} />}
        {view && view.items_total > view.items.length && <p className="text-xs text-fg">Showing {view.items.length} of {view.items_total}.</p>}
        {view && !view.items_complete && <p className="text-xs text-fg">This project holds more work than one screen reads. Open each section for the full list.</p>}
      </Card>
      <Card id="mission-history" title="History">
        {!view && !mission.error && <Skeleton lines={4} />}
        {view && <History view={view} />}
      </Card>
    </div>
  );
}
