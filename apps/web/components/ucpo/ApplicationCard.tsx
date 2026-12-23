"use client";

import { useState } from 'react';
import type { UcpoInheritance, UcpoSiteView } from '@amc/shared';
import { getInheritance } from '../../lib/api/ucpo';
import { Badge, Button, Card, KeyValue, RunnerOutput, useRunner } from '../agency/ui';

type Application = NonNullable<UcpoSiteView['application']>;
type Tone = 'success' | 'danger' | 'neutral';

/** The browser's own result for one behaviour. Anything without a result is not tested, never assumed to work. */
function journeyResult(view: UcpoSiteView, reqRef: string): { label: string; tone: Tone } {
  const found = view.browser_qa?.checks.find((c) => c.check === 'app_journey' && c.req_refs.includes(reqRef));
  if (found?.result === 'PASS') return { label: 'Works', tone: 'success' };
  if (found?.result === 'FAIL') return { label: 'Fails', tone: 'danger' };
  return { label: 'Not tested', tone: 'neutral' };
}

function Journeys({ view, application }: { view: UcpoSiteView; application: Application }) {
  return (
    <ul className="flex flex-col gap-2 text-sm">
      {application.journeys.map((j) => {
        const { label, tone } = journeyResult(view, j.req_ref);
        return <li key={j.journey_id} className="flex flex-wrap items-center gap-2"><Badge label={label} tone={tone} /> <span>{j.statement}</span></li>;
      })}
    </ul>
  );
}

/** What the generated application does, tested behaviour by behaviour, and what it is not. */
export function ApplicationCard({ view }: { view: UcpoSiteView }) {
  const application = view.application;
  if (!application) return null;
  return (
    <Card title="Application" id="ucpo-application"
      description="A working list on its own page. Entries are kept in the visitor's browser. No server exists, so nothing is shared or backed up.">
      <KeyValue items={[
        ['Page', application.route],
        ['Fields', application.fields.map((f) => f.label).join(', ')],
        ['Needed before connecting a server', application.backend_boundary.required_before_integration.join(', ')],
      ]} />
      <Journeys view={view} application={application} />
    </Card>
  );
}

const SURFACE = { website: 'Website', application: 'Application', media: 'Media' } as const;
const VERDICT = {
  CONSISTENT: 'Everything checked follows the approved brand.',
  DRIFTED: 'Something no longer follows the approved brand. Make it again below with the same site id.',
  INCOMPLETE: 'Nothing has drifted, but not everything could be checked.',
  NOT_BRAND_BOUND: 'This site was not made from an approved brand, so there is nothing to compare it with.',
} as const;
const CHECK: Record<UcpoInheritance['checks'][number]['result'], { label: string; tone: Tone }> = {
  PASS: { label: 'Matches', tone: 'success' }, FAIL: { label: 'Drifted', tone: 'danger' }, NOT_RUN: { label: 'Not checked', tone: 'neutral' },
};

export function InheritanceResult({ report }: { report: UcpoInheritance }) {
  return (
    <div className="flex flex-col gap-2" role="status">
      <p className="text-sm font-semibold text-fg-strong">{VERDICT[report.status]}</p>
      <ul className="flex flex-col gap-2 text-sm">
        {report.checks.map((c) => (
          <li key={`${c.surface}-${c.check}`} className="flex flex-wrap items-center gap-2">
            <Badge label={CHECK[c.result].label} tone={CHECK[c.result].tone} />
            <span>{SURFACE[c.surface]}, {c.check.replaceAll('_', ' ')}: {c.detail}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Changes when the project, the site or any stored stage changes: a report describes exactly one of these. */
export const siteRevision = (view: UcpoSiteView): string =>
  [view.project_id, view.site_id, ...Object.entries(view.stages).map(([stage, s]) => `${stage}@${s.version}`).sort()].join('|');

/** Compares stored files with the brand as it is approved now. Changes nothing. */
export function BrandCheck({ view }: { view: UcpoSiteView }) {
  const runner = useRunner();
  const [report, setReport] = useState<UcpoInheritance | null>(null);
  return (
    <Card title="Brand check" id="ucpo-inheritance"
      description="Reads the stored website, application and media and compares them with the brand that is approved now. It changes nothing.">
      <div><Button disabled={runner.busy} onClick={() => runner.run('Brand check', async () => {
        setReport(await getInheritance(view.project_id, view.site_id));
      })}>Check against the brand</Button></div>
      <RunnerOutput message={null} error={runner.error} />
      {report && <InheritanceResult report={report} />}
    </Card>
  );
}
