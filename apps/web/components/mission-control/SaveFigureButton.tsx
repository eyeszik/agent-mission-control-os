import { useId, useState } from 'react';
import type { FigureDraft } from '../../lib/results/savedFigures';

const BUTTON = 'self-start px-1.5 py-0.5 rounded-sm border border-zinc-700 text-zinc-300 hover:text-zinc-100 disabled:opacity-40';

export type SaveFigure = (figure: FigureDraft, replaces: boolean) => Promise<void>;
interface Props { figure: FigureDraft; replaces: boolean; onSave: SaveFigure }

/** Names the exact figure it saves, because a project can list the same result for many periods. */
function SaveNow({ figure, replaces, onSave, label }: Props & { label: string }) {
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try {
      await onSave(figure, replaces);
    } finally {
      setBusy(false);
    }
  };
  return (
    <button type="button" disabled={busy} onClick={() => void save()} aria-label={`${label}: ${nameOf(figure)}`} className={BUTTON}>
      {busy ? 'Saving…' : label}
    </button>
  );
}

const nameOf = (figure: FigureDraft): string => `${figure.shows}, ${String(figure.body.window).replace('/', ' to ')}, ${figure.body.scope}`;

/** Someone took this exact number out of use: says who and why, and one press never brings it back. */
function SaveAgain({ withdrawn, ...props }: Props & { withdrawn: NonNullable<FigureDraft['withdrawn']> }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const label = props.replaces ? 'Replace with this figure' : 'Save as verified figure';
  return (
    <div className="flex flex-col gap-1">
      <p className="text-amber-300 break-words">
        {withdrawn.withdrawn_by} withdrew this number on {withdrawn.withdrawn_at.slice(0, 10)}: {withdrawn.reason}
      </p>
      <button type="button" aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}
        aria-label={`${open ? 'Cancel: ' : ''}${label}…: ${nameOf(props.figure)}`} className={BUTTON}>
        {open ? 'Cancel' : `${label}…`}
      </button>
      <div id={id} hidden={!open}>
        {open && (
          <div className="flex flex-col gap-1">
            <p className="text-zinc-400">Only go on if that reason no longer applies. If the number is wrong, record the right one instead.</p>
            <SaveNow {...props} label={props.replaces ? 'Replace with it anyway' : 'Save it anyway'} />
          </div>
        )}
      </div>
    </div>
  );
}

export function SaveFigureButton(props: Props) {
  const { withdrawn } = props.figure;
  if (withdrawn) return <SaveAgain key={withdrawn.memory_id} withdrawn={withdrawn} {...props} />;
  return <SaveNow {...props} label={props.replaces ? 'Replace with this figure' : 'Save as verified figure'} />;
}
