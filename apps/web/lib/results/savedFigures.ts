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

const claims = (records: readonly MemoryRecord[]): MemoryRecord[] =>
  records.filter((r) => r.scope === 'M5_PERFORMANCE' && r.authority === 'VERIFIED_EVIDENCE' && r.status === 'ACTIVE');

export interface FigureToSave {
  subjectKey: string;
  body: Record<string, string | number>;
  sourceRefs: string[];
}
/** What can be done with a result: nothing, or it is saved already, or it can be saved exactly like this. */
export type SaveChoice = { state: 'NOT_CONFIRMED' } | { state: 'VERIFIED' | 'EXPIRED' } | { state: 'SAVEABLE'; figure: FigureToSave };

/** An outdated record about this figure alone is replaced; one that holds other figures too keeps its own subject. */
function subjectFor(own: string, outdated: MemoryRecord | undefined): string {
  const figures = Object.keys(outdated?.body ?? {}).filter((key) => !NOT_FIGURES.has(key));
  return outdated && figures.length === 1 ? outdated.subject_key : own;
}

/** Only a confirmed marketing result can be saved, always with its own period, scope and evidence. */
export function saveChoice(reading: MetricReading, records: readonly MemoryRecord[], now: Date = new Date()): SaveChoice {
  const { metric_id: metric, value, window, scope } = reading;
  if (reading.kind !== 'MARKETING' || reading.status !== 'MEASURED' || value == null || !window || !scope) return { state: 'NOT_CONFIRMED' };
  const about = claims(records).filter((r) => metric in r.body && r.body.window === window && r.body.scope === scope);
  const standings = about.map((r) => standingOf(r, now));
  if (standings.includes('VERIFIED')) return { state: 'VERIFIED' };
  if (standings.includes('EXPIRED')) return { state: 'EXPIRED' };
  const subjectKey = subjectFor(`performance.${metric}.${window}.${scope}`, about[0]);
  return { state: 'SAVEABLE', figure: { subjectKey, body: { [metric]: value, window, scope }, sourceRefs: reading.evidence_refs } };
}

/** The figures saved as verified that still stand for their subject, those needing attention first, then the newest. */
export function savedFigures(records: readonly MemoryRecord[], readings: readonly MetricReading[], now: Date = new Date()): SavedFigure[] {
  return claims(records)
    .map((r) => ({ record: r, standing: standingOf(r, now) }))
    .sort((a, b) => Number(a.standing === 'VERIFIED') - Number(b.standing === 'VERIFIED') || b.record.created_at.localeCompare(a.record.created_at))
    .map(({ record, standing }) => ({
      id: record.memory_id, standing, figures: figuresOf(record, readings), about: aboutOf(record.body),
      savedBy: record.created_by, savedOn: record.created_at.slice(0, 10),
    }));
}
