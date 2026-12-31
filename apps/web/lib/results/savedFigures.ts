import type { MemoryRecord, MetricReading } from '@amc/shared';

/** What a figure is about, or who promoted it: shown as such, never as a figure. */
const NOT_FIGURES: ReadonlySet<string> = new Set(['window', 'scope', 'experiment_id', 'promoted_from', 'promoted_by']);

export type Standing = 'VERIFIED' | 'OUTDATED' | 'EXPIRED';
export interface SavedFigure {
  id: string;
  standing: Standing;
  figures: { name: string; value: string }[];
  about: string;
  savedBy: string;
  savedOn: string;
}

export function formatValue(value: number, unit: string): string {
  if (unit === 'ratio') return `${Number((value * 100).toFixed(2))}%`;
  return `${Number(value.toFixed(2))} ${unit}`;
}

/** The same rule the server resolves memory by: outdated or past its date means it no longer counts. */
function standingOf(record: MemoryRecord, now: Date): Standing {
  if (record.outdated) return 'OUTDATED';
  return record.fresh_until && new Date(record.fresh_until) < now ? 'EXPIRED' : 'VERIFIED';
}

/** A KPI is named and formatted as in the measurements list; a recorded input has no unit there, so it is shown exactly. */
function figuresOf(record: MemoryRecord, readings: readonly MetricReading[]): SavedFigure['figures'] {
  return Object.entries(record.body).flatMap(([key, value]) => {
    if (NOT_FIGURES.has(key) || typeof value !== 'number') return [];
    const kpi = readings.find((reading) => reading.metric_id === key);
    return [{ name: kpi?.label ?? key.replaceAll('_', ' '), value: kpi ? formatValue(value, kpi.unit) : String(value) }];
  });
}

function aboutOf(body: MemoryRecord['body']): string {
  const text = (key: string): string | null => (typeof body[key] === 'string' ? body[key] : null);
  const experiment = text('experiment_id');
  const parts = [text('window')?.replace('/', ' to '), text('scope'), experiment && `experiment ${experiment}`].filter(Boolean);
  return parts.length > 0 ? parts.join(', ') : 'Period and scope were not saved with it';
}

/** The figures saved as verified that still stand for their subject, those needing attention first, then the newest. */
export function savedFigures(records: readonly MemoryRecord[], readings: readonly MetricReading[], now: Date = new Date()): SavedFigure[] {
  return records
    .filter((r) => r.scope === 'M5_PERFORMANCE' && r.authority === 'VERIFIED_EVIDENCE' && r.status === 'ACTIVE')
    .map((r) => ({ record: r, standing: standingOf(r, now) }))
    .sort((a, b) => Number(a.standing === 'VERIFIED') - Number(b.standing === 'VERIFIED') || b.record.created_at.localeCompare(a.record.created_at))
    .map(({ record, standing }) => ({
      id: record.memory_id, standing, figures: figuresOf(record, readings), about: aboutOf(record.body),
      savedBy: record.created_by, savedOn: record.created_at.slice(0, 10),
    }));
}
