import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { MissionViewSchema, type MissionWorkItem } from '@amc/shared';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { History, WorkTable } from '../components/agency/views/MissionStatusView';
import { needSummary, placeOf } from '../lib/agency/missionView';

const recorded = JSON.parse(readFileSync(join(__dirname, '../../../packages/shared/tests/fixtures/ace12.json'), 'utf-8'));
const view = MissionViewSchema.parse(recorded.mission_view);
const file = view.items.find((i) => i.kind === 'FILE');
if (!file) throw new Error('fixture has no file');

const table = (item: MissionWorkItem) => renderToStaticMarkup(<WorkTable view={{ ...view, items: [item] }} />);

describe('mission status', () => {
  it('shows all four facts for each piece of work, in words', () => {
    const html = renderToStaticMarkup(<WorkTable view={view} />);
    for (const label of ['Asked for', 'Allowed', 'Done', 'Checked']) expect(html).toContain(`>${label}</th>`);
    expect(html.match(/<tr/g)?.length).toBe(view.items.length + 1);
    expect(html).toContain('Not recorded');
  });

  it('never words an unrecorded check as a pass', () => {
    const html = table({ ...file, checked: { state: 'NOT_RECORDED', detail: 'No check of this version is recorded' }, asked: file.allowed, allowed: file.allowed, done: file.allowed });
    expect(html).toContain('Not recorded');
    expect(html).toContain('No check of this version is recorded');
  });

  it('shows a hostile title as text', () => {
    expect(table({ ...file, title: '<img src=x onerror=alert(1)>' })).not.toContain('<img');
  });

  it('opens the workspace of this project, not the default one', () => {
    expect(placeOf('workspace', 'prj a&b')).toEqual({ kind: 'link', href: '/mission-control?mode=projects&project=prj%20a%26b' });
    expect(placeOf('approvals', 'p')).toEqual({ kind: 'section', section: 'approvals' });
    expect(table({ ...file, section: 'workspace' })).toContain(`project=${view.project_id}`);
  });

  it('counts what is waiting in plain words', () => {
    expect(needSummary({ CHECK_OUTCOME: 1, DECIDE: 2, FIX: 0, CONTINUE: 0 })).toBe('1 outcome to check, 2 decisions waiting');
    expect(needSummary({ CHECK_OUTCOME: 0, DECIDE: 0, FIX: 0, CONTINUE: 0 })).toBe('Nothing is waiting on a person');
  });

  it('says when older history is left out', () => {
    expect(renderToStaticMarkup(<History view={{ ...view, history_complete: false }} />)).toContain('Only the newest entries are shown');
    expect(renderToStaticMarkup(<History view={{ ...view, history_complete: true }} />)).not.toContain('Only the newest entries');
  });
});
