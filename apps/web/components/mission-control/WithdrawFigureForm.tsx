import { useId, useState } from 'react';
import type { SavedFigure } from '../../lib/results/savedFigures';

const BUTTON = 'self-start px-1.5 py-0.5 rounded-sm border border-zinc-700 text-zinc-300 hover:text-zinc-100 disabled:opacity-40';

export type WithdrawFigure = (figure: SavedFigure, reason: string) => Promise<void>;

/** Asks for the reason first, so one press never takes a figure away. What was typed is kept when it does not work. */
export function WithdrawFigureForm({ figure, onWithdraw }: { figure: SavedFigure; onWithdraw: WithdrawFigure }) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const id = useId();
  const name = `${figure.figures.map((item) => `${item.name}: ${item.value}`).join(', ') || 'figure'}, ${figure.about}`;
  const withdraw = async () => {
    setBusy(true);
    try {
      await onWithdraw(figure, reason.trim());
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="flex flex-col gap-1">
      <button type="button" aria-expanded={open} aria-controls={id} disabled={busy} onClick={() => setOpen(!open)}
        aria-label={`${open ? 'Cancel withdrawing' : 'Withdraw'}: ${name}`} className={BUTTON}>
        {open ? 'Cancel' : 'Withdraw…'}
      </button>
      <div id={id} hidden={!open}>
        {open && (
          <div className="flex flex-col gap-1">
            <label htmlFor={`${id}-reason`} className="text-zinc-400">Why should nobody use this figure? The reason stays in the project history.</label>
            <input id={`${id}-reason`} value={reason} maxLength={500} disabled={busy} onChange={(event) => setReason(event.target.value)}
              className="w-full bg-zinc-900 border border-zinc-700 rounded-sm px-1 text-zinc-200" />
            <button type="button" disabled={busy || reason.trim().length < 3} onClick={() => void withdraw()} className={BUTTON}>
              {busy ? 'Withdrawing…' : 'Withdraw this figure'}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
