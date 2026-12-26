import type { Lifecycle } from '@amc/shared';
import { labelOf } from '../../../lib/agency/status';
import { Badge } from '../ui';

/** The ten lifecycle stages in order. Shared by Overview and Mission status so they can't word them differently. */
export function StageStrip({ stages }: { stages: Lifecycle['stages'] }) {
  return (
    <ol className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
      {stages.map((s) => (
        <li key={s.stage} className="flex min-w-0 flex-col items-start gap-1 rounded-md border border-line p-3">
          <span className="text-xs text-fg">{s.depends_on.length ? `after ${s.depends_on.map((d) => d.toLowerCase()).join(', ')}` : 'start'}</span>
          <span className="text-sm font-medium text-fg-strong">{labelOf(s.stage)}</span>
          <Badge status={s.status} wrap />
        </li>
      ))}
    </ol>
  );
}
