// Load independent sections side by side without letting one refusal hide the others.

export type Settled<T> = { ok: true; value: T } | { ok: false; error: string };

export const settle = <T,>(work: Promise<T>): Promise<Settled<T>> => work.then(
  (value) => ({ ok: true as const, value }),
  (e: unknown) => ({ ok: false as const, error: e instanceof Error ? e.message : String(e) }),
);

export const valueOf = <T,>(result: Settled<T>): T | null => (result.ok ? result.value : null);

/** One line per distinct cause, naming every section it withheld. */
export function describeFailures(sections: Record<string, Settled<unknown>>): string[] {
  const byCause = new Map<string, string[]>();
  for (const [name, result] of Object.entries(sections)) {
    if (!result.ok) byCause.set(result.error, [...(byCause.get(result.error) ?? []), name]);
  }
  return [...byCause].map(([cause, names]) => `Not shown (${names.join(', ')}): ${cause}`);
}
