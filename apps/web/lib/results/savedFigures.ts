import type { MemoryRecord, MetricReading, WithdrawnFigure } from '@amc/shared';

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
  /** What the confirmed measurements show now for the same figures, when this one can no longer be used. */
  replacement: FigureDraft | null;
}

/** A figure ready to be saved. The server checks it against the measurements it cites. */
export interface FigureDraft {
  subjectKey: string;
  body: Record<string, string | number>;
  sourceRefs: string[];
  goodUntil: string | null;
  shows: string;
  /** The figure it replaces had an end date that has passed, so the new one is saved without it. */
  dropsEndDate: boolean;
  /** Who took this very number out of use, and why. Null when nobody did. */
  withdrawn: WithdrawnFigure | null;
}

type ConfirmedReading = MetricReading & { value: number; window: string; scope: string };

export function formatValue(value: number, unit: string): string {
  if (unit === 'ratio') return `${Number((value * 100).toFixed(2))}%`;
  return `${Number(value.toFixed(2))} ${unit}`;
}

/** Only a real marketing result can be saved: never test data, a missing number or a count of our own work. */
function isConfirmed(reading: MetricReading): reading is ConfirmedReading {
  return reading.kind === 'MARKETING' && reading.status === 'MEASURED' && reading.value != null && Boolean(reading.window) && Boolean(reading.scope);
}

function draftOf(readings: ConfirmedReading[], subjectKey: string): FigureDraft {
  const [{ window, scope }] = readings;
  return {
    subjectKey, goodUntil: null, dropsEndDate: false, withdrawn: null,
    body: { ...Object.fromEntries(readings.map((r) => [r.metric_id, r.value])), window, scope },
    sourceRefs: [...new Set(readings.flatMap((r) => r.evidence_refs))],
    shows: readings.map((r) => `${r.label}: ${formatValue(r.value, r.unit)}`).join(', '),
  };
}

const isPassed = (date: string | null | undefined, now: Date): boolean => Boolean(date) && new Date(String(date)) < now;
const isClaim = (r: MemoryRecord): boolean => r.scope === 'M5_PERFORMANCE' && r.authority === 'VERIFIED_EVIDENCE' && r.status === 'ACTIVE';

/** Only when every figure in the record has a confirmed reading for the same period and scope, so nothing is dropped or swapped. */
function replacementFor(record: MemoryRecord, readings: readonly MetricReading[], now: Date): FigureDraft | null {
  const names = Object.keys(record.body).filter((key) => !NOT_FIGURES.has(key));
  const current = names.flatMap((name) =>
    readings.filter(isConfirmed).filter((r) => r.metric_id === name && r.window === record.body.window && r.scope === record.body.scope));
  if (names.length === 0 || current.length !== names.length) return null;
  const passed = isPassed(record.fresh_until, now);
  return { ...draftOf(current, record.subject_key), goodUntil: passed ? null : record.fresh_until ?? null, dropsEndDate: passed };
}

/** The same rule the server resolves memory by: outdated or past its date means it no longer counts. */
function standingOf(record: MemoryRecord, now: Date): Standing {
  if (record.outdated) return 'OUTDATED';
  return isPassed(record.fresh_until, now) ? 'EXPIRED' : 'VERIFIED';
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
    .filter(isClaim)
    .map((r) => ({ record: r, standing: standingOf(r, now) }))
    .sort((a, b) => Number(a.standing === 'VERIFIED') - Number(b.standing === 'VERIFIED') || b.record.created_at.localeCompare(a.record.created_at))
    .map(({ record, standing }) => ({
      id: record.memory_id, standing, figures: figuresOf(record, readings), about: aboutOf(record.body),
      savedBy: record.created_by, savedOn: record.created_at.slice(0, 10),
      replacement: standing === 'VERIFIED' ? null : replacementFor(record, readings, now),
    }));
}

/** What saving this reading would write, or null when it is not a confirmed result or a saved figure already covers it. */
export function draftToSave(reading: MetricReading, records: readonly MemoryRecord[], readings: readonly MetricReading[], now: Date = new Date()): FigureDraft | null {
  if (!isConfirmed(reading)) return null;
  const covered = records.some((r) => isClaim(r) && typeof r.body[reading.metric_id] === 'number'
    && r.body.window === reading.window && r.body.scope === reading.scope
    && (standingOf(r, now) === 'VERIFIED' || replacementFor(r, readings, now) !== null));
  return covered ? null : draftOf([reading], `performance.${reading.metric_id}.${reading.window}.${reading.scope}`);
}

/**
 * The newest withdrawal of a number this figure holds, for the same period and scope. A corrected number is another figure.
 * An older record may not say its period or scope; it still counts, because the number may be the one that was withdrawn.
 */
export function withdrawalOf(figure: FigureDraft, withdrawals: readonly WithdrawnFigure[]): WithdrawnFigure | null {
  const about = (w: WithdrawnFigure): boolean => ['window', 'scope'].every((key) => w.body[key] == null || w.body[key] === figure.body[key]);
  const names = Object.keys(figure.body).filter((key) => !NOT_FIGURES.has(key));
  return withdrawals.find((w) => about(w) && names.some((name) => w.body[name] === figure.body[name])) ?? null;
}

export function withWarning<T extends FigureDraft | null>(figure: T, withdrawals: readonly WithdrawnFigure[]): T {
  return figure && { ...figure, withdrawn: withdrawalOf(figure, withdrawals) };
}
