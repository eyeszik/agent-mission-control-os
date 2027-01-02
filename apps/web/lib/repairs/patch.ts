// Reads a unified diff for display. Anything it does not recognise is kept as plain text, never dropped.

export type PatchLine = { kind: 'add' | 'remove' | 'same' | 'hunk' | 'note'; text: string; before: number | null; after: number | null };
export type PatchFile = { path: string; added: number; removed: number; lines: PatchLine[] };

const HUNK = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/;

type Cursor = { before: number; after: number; oldLeft: number; newLeft: number };

function bodyLine(raw: string, at: Cursor): PatchLine | null {
  const sign = raw[0] ?? ' ';
  if (sign === '+' && at.newLeft > 0) { at.newLeft -= 1; return { kind: 'add', text: raw, before: null, after: at.after++ }; }
  if (sign === '-' && at.oldLeft > 0) { at.oldLeft -= 1; return { kind: 'remove', text: raw, before: at.before++, after: null }; }
  if (sign !== ' ' || at.oldLeft === 0 || at.newLeft === 0) return null;
  at.oldLeft -= 1;
  at.newLeft -= 1;
  return { kind: 'same', text: raw, before: at.before++, after: at.after++ };
}

/** Hunk sizes decide what is content, so a removed line that starts with `--` is never read as a file header. */
export function readPatch(patch: string): PatchFile[] {
  const files: PatchFile[] = [];
  const at: Cursor = { before: 0, after: 0, oldLeft: 0, newLeft: 0 };
  const current = (): PatchFile => {
    if (files.length === 0) files.push({ path: 'Unnamed file', added: 0, removed: 0, lines: [] });
    return files[files.length - 1];
  };
  for (const raw of patch.replace(/\n$/, '').split('\n')) {
    const line = at.oldLeft + at.newLeft > 0 ? bodyLine(raw, at) : null;
    const hunk = line ? null : HUNK.exec(raw);
    if (line) {
      current().lines.push(line);
      if (line.kind === 'add') current().added += 1;
      if (line.kind === 'remove') current().removed += 1;
    } else if (hunk) {
      Object.assign(at, { before: Number(hunk[1]), oldLeft: Number(hunk[2] ?? 1), after: Number(hunk[3]), newLeft: Number(hunk[4] ?? 1) });
      current().lines.push({ kind: 'hunk', text: raw, before: null, after: null });
    } else if (raw.startsWith('--- ')) {
      files.push({ path: raw.slice(4).replace(/^a\//, ''), added: 0, removed: 0, lines: [] });
    } else if (!raw.startsWith('+++ ')) {
      current().lines.push({ kind: 'note', text: raw, before: null, after: null });
    }
  }
  return files;
}
