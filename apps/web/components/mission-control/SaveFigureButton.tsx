import { useState } from 'react';
import type { FigureDraft } from '../../lib/results/savedFigures';

export type SaveFigure = (figure: FigureDraft, replaces: boolean) => Promise<void>;

/** Names the exact figure it saves, because a project can list the same result for many periods. */
export function SaveFigureButton({ figure, replaces, onSave }: { figure: FigureDraft; replaces: boolean; onSave: SaveFigure }) {
  const [busy, setBusy] = useState(false);
  const label = replaces ? 'Replace with this figure' : 'Save as verified figure';
  const save = async () => {
    setBusy(true);
    try {
      await onSave(figure, replaces);
    } finally {
      setBusy(false);
    }
  };
  return (
    <button type="button" disabled={busy} onClick={() => void save()}
      aria-label={`${label}: ${figure.shows}, ${String(figure.body.window).replace('/', ' to ')}, ${figure.body.scope}`}
      className="self-start px-1.5 py-0.5 rounded-sm border border-zinc-700 text-zinc-300 hover:text-zinc-100 disabled:opacity-40">
      {busy ? 'Saving…' : label}
    </button>
  );
}
