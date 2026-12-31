import type { SavedFigure, Standing } from '../../lib/results/savedFigures';

const STANDING: Record<Standing, { label: string; tone: string; warning: string | null }> = {
  VERIFIED: { label: 'Verified', tone: 'text-emerald-300', warning: null },
  OUTDATED: { label: 'Outdated', tone: 'text-amber-300', warning: 'Do not use this figure. The confirmed measurements no longer show it.' },
  EXPIRED: { label: 'Expired', tone: 'text-amber-300', warning: 'Check this figure before you use it. The date it was good until has passed.' },
};

function FigureRow({ figure }: { figure: SavedFigure }) {
  const { label, tone, warning } = STANDING[figure.standing];
  return (
    <li className="py-1 border-b border-zinc-800/60">
      <div className="flex flex-wrap justify-between gap-2">
        <ul>
          {figure.figures.map(({ name, value }) => <li key={name} className={warning ? 'text-zinc-400' : 'text-zinc-100'}>{name}: {value}</li>)}
          {figure.figures.length === 0 && <li className="text-zinc-400">This record holds no measured figure</li>}
        </ul>
        <span className={tone}>{label}</span>
      </div>
      {warning && <p className={tone}>{warning}</p>}
      <p className="text-zinc-400 break-words">{figure.about}. Saved by {figure.savedBy} on {figure.savedOn}.</p>
    </li>
  );
}

/** Figures the project keeps as verified, and whether its measurements still show them. */
export function SavedFigures({ figures }: { figures: SavedFigure[] }) {
  const warnings = figures.filter((figure) => figure.standing !== 'VERIFIED').length;
  return (
    <div role="group" aria-label="Saved figures" tabIndex={0} className="flex flex-col gap-1 text-xs overflow-auto max-h-64">
      <h3 className="text-zinc-400">Saved figures</h3>
      {warnings > 0 && <p className="text-amber-300">{warnings === 1 ? '1 saved figure needs' : `${warnings} saved figures need`} attention.</p>}
      {figures.length === 0
        ? <p className="text-zinc-400">No verified figures have been saved for this project.</p>
        : <ul>{figures.map((figure) => <FigureRow key={figure.id} figure={figure} />)}</ul>}
    </div>
  );
}
