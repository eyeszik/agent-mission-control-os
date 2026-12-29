import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { CalendarEntrySchema } from '@amc/shared';
import { ScheduledWorkList, describeReadiness, describeWarning } from '../components/mission-control/ScheduledWorkList';
import { getCalendarEntries, moveScheduledJob, type CalendarEntry } from '../lib/api/projects';

const fixture = JSON.parse(readFileSync(join(__dirname, '../../../packages/shared/tests/fixtures/project-os.json'), 'utf-8'));
const blocked = CalendarEntrySchema.parse(fixture.CalendarEntry);
const ready: CalendarEntry = { ...blocked, job_id: 'j2', readiness: 'READY', readiness_reasons: [] };
const noop = () => undefined;

const render = (entries: CalendarEntry[], truncated = false) =>
  renderToStaticMarkup(<ScheduledWorkList entries={entries} truncated={truncated} onReschedule={noop} onCancel={noop} />);

function respond(body: unknown) {
  return vi.fn().mockResolvedValue(new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } }));
}

afterEach(() => vi.unstubAllGlobals());

describe('scheduled work', () => {
  it('shows why work is blocked, and its time in the calendar zone', () => {
    const html = render([blocked]);
    expect(html).toContain('DEPENDENCY_INVALIDATED:a0');
    expect(html).toContain('2026-09-30 20:00 America/New_York');
  });

  it('says in words when the client is the reason, and what to do about a missed time', () => {
    const because = (code: string) => describeReadiness({ ...blocked, readiness_reasons: [code] });
    expect(because('CLIENT_NOT_ACTIVE:OFFBOARDING')).toBe('Blocked: the client is being offboarded');
    expect(because('CLIENT_NOT_ACTIVE:ARCHIVED')).toBe('Blocked: the client is archived');
    expect(because('DUE_BEFORE_CLIENT_RESTORED')).toContain('choose a new time');
    expect(because('RIGHTS_EXPIRED')).toBe('Blocked: RIGHTS_EXPIRED');
  });

  it('never presents a dry run as a publication', () => {
    expect(describeReadiness(ready)).toContain('nothing is published');
    expect(describeReadiness({ ...ready, publication_mode: 'LIVE' })).toBe('Ready');
  });

  it('shows a warning beside work that is still ready', () => {
    const html = render([{ ...ready, warnings: ['CHANNEL_RULES_UNKNOWN:facebook'] }]);
    expect(html).toContain('nothing is published');
    expect(html).toContain('Check: limits for facebook are not known, so the text was not checked');
    expect(describeWarning('CHANNEL_TEXT_NOT_CHECKED:instagram:caption')).toBe('Check: the draft has no caption, so its length was not checked');
    expect(describeWarning('CHANNEL_GUIDELINE:email:subject:61>60')).toBe('Check: the subject is longer than advised (61 of 60)');
    expect(describeWarning('SOMETHING_NEW:a')).toBe('Check: SOMETHING_NEW:a');
  });

  it('offers edits only for work that has not started', () => {
    expect(render([blocked])).toContain('aria-label="Cancel Fresh"');
    expect(render([{ ...blocked, status: 'ENQUEUED', readiness: 'CLOSED' }])).not.toContain('<button');
  });

  it('says when the list is cut short or empty', () => {
    expect(render([ready], true)).toContain('Showing the first 1');
    expect(render([])).toContain('Nothing is scheduled');
  });
});

describe('calendar client', () => {
  it('sends the time the operator was shown with a move', async () => {
    const fetchMock = respond({ job: fixture.ScheduledJob });
    vi.stubGlobal('fetch', fetchMock);
    await moveScheduledJob('p1', 'j1', { expectedDueAt: blocked.due_at, scheduledFor: '2027-01-01T00:00:00.000Z' });
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toContain('/projects/p1/scheduled-jobs/j1/move');
    expect(JSON.parse(init.body)).toEqual({ expected_due_at: blocked.due_at, scheduled_for: '2027-01-01T00:00:00.000Z' });
  });

  it('refuses an entry that does not match the contract', async () => {
    vi.stubGlobal('fetch', respond({ entries: [{ ...blocked, readiness: 'PUBLISHED' }], truncated: false }));
    await expect(getCalendarEntries('p1')).rejects.toThrow();
  });
});
