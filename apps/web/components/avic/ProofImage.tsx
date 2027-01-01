"use client";

import { useEffect, useRef, useState } from 'react';
import type { AvicNoteRegion, AvicProofRef } from '@amc/shared';
import { fetchProof } from '../../lib/api/avic';
import { boxStyle, cropStyle, proofKey, proofLabel, regionFromCorners } from '../../lib/avic/notes';
import { ErrorNote, Skeleton } from '../agency/ui';

/** The object URL of one exact stored proof, or null while it loads. */
export function useProof(projectId: string, proof: AvicProofRef): { url: string | null; error: string | null } {
  const [loaded, setLoaded] = useState<{ key: string; url: string | null; error: string | null }>({ key: '', url: null, error: null });
  const key = `${projectId}/${proofKey(proof)}`;
  const wanted = useRef(proof);
  wanted.current = proof;
  useEffect(() => {
    let disposed = false;
    let made: string | null = null;
    fetchProof(projectId, wanted.current)
      .then(({ blob }) => { if (disposed) return; made = URL.createObjectURL(blob); setLoaded({ key, url: made, error: null }); })
      .catch(() => { if (!disposed) setLoaded({ key, url: null, error: 'This proof could not be loaded.' }); });
    return () => { disposed = true; if (made) URL.revokeObjectURL(made); };
  }, [projectId, key]);
  return loaded.key === key ? loaded : { url: null, error: null };
}

interface ProofProps { projectId: string; proof: AvicProofRef; region: AvicNoteRegion | null; width: number; height: number }

/**
 * A whole proof with the region marked. The border belongs to the outer frame, so the marker is placed on the artwork
 * alone. ``onRegion`` lets a pointer draw a region; the same values can always be typed.
 */
export function ProofImage({ projectId, proof, region, width, height, onRegion }: ProofProps & { onRegion?: (r: AvicNoteRegion) => void }) {
  const { url, error } = useProof(projectId, proof);
  const start = useRef<[number, number] | null>(null);
  const at = (e: React.PointerEvent<HTMLDivElement>): [number, number] => {
    const box = e.currentTarget.getBoundingClientRect();
    return [(e.clientX - box.left) / box.width, (e.clientY - box.top) / box.height];
  };
  if (error) return <ErrorNote error={error} />;
  if (!url) return <Skeleton lines={6} />;
  return (
    <div className="w-full max-w-md overflow-hidden rounded-md border border-line">
      <div className={`relative ${onRegion ? 'cursor-crosshair touch-none' : ''}`} data-testid="avic-proof"
        onPointerDown={onRegion && ((e) => { start.current = at(e); e.currentTarget.setPointerCapture(e.pointerId); e.preventDefault(); })}
        onPointerMove={onRegion && ((e) => { if (start.current) onRegion(regionFromCorners(start.current, at(e))); })}
        onPointerUp={onRegion && (() => { start.current = null; })} onPointerCancel={onRegion && (() => { start.current = null; })}>
        <img src={url} alt={`Full proof of ${proofLabel(proof)}`} width={width} height={height} draggable={false} className="block h-auto w-full" />
        {/* One light and one dark line in either theme, so the marker shows on any artwork. */}
        {region && <span aria-hidden="true" data-testid="avic-marker" style={boxStyle(region)}
          className="pointer-events-none absolute border-2 border-surface outline-2 outline-fg-strong" />}
      </div>
    </div>
  );
}

/** The marked detail, at the size it will be viewed. Scrolls inside its own frame when that is wider than the screen. */
export function ProofCrop({ projectId, proof, region, width, height, shown }: ProofProps & { region: AvicNoteRegion; shown: number }) {
  const { url, error } = useProof(projectId, proof);
  if (error) return <ErrorNote error={error} />;
  if (!url) return <Skeleton lines={2} />;
  const style = cropStyle(region, shown, height / width);
  return (
    <div className="max-w-full self-start overflow-x-auto rounded-md border border-line" tabIndex={0} role="group"
      aria-label={`Detail of ${proofLabel(proof)}`}>
      <div className="overflow-hidden" style={style.frame}>
        <img src={url} alt={`Marked detail of ${proofLabel(proof)}`} style={style.image} data-testid="avic-crop" />
      </div>
    </div>
  );
}
