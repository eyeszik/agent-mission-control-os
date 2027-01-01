import type { AvicNote, AvicNotePlacement, AvicNoteRegion, AvicNoteReview, AvicNoteView, AvicProofRef } from '@amc/shared';
import type { NoteSize } from '../api/avic';

// Pure rules for visual notes: region arithmetic in ten-thousandths of the artwork, and the words for each state.

export const SCALE = 10000;
export const MIN_SIDE = 100;
export type RegionText = Record<keyof AvicNoteRegion, string>;   // percentages, as typed

export const toText = (r: AvicNoteRegion): RegionText =>
  ({ x: String(r.x / 100), y: String(r.y / 100), width: String(r.width / 100), height: String(r.height / 100) });

/** The typed percentages as a region, or why they are not one. */
export function parseRegion(text: RegionText): { region: AvicNoteRegion | null; reason: string | null } {
  const read = (v: string) => (v.trim() === '' ? NaN : Math.round(Number(v) * 100));
  const region = { x: read(text.x), y: read(text.y), width: read(text.width), height: read(text.height) };
  if (Object.values(region).some((v) => !Number.isFinite(v))) return { region: null, reason: 'Enter a number in each region field.' };
  if (region.x < 0 || region.y < 0 || region.width < MIN_SIDE || region.height < MIN_SIDE) {
    return { region: null, reason: 'Left and top start at 0; width and height are at least 1%.' };
  }
  if (region.x + region.width > SCALE || region.y + region.height > SCALE) return { region: null, reason: 'The region goes past the edge of the artwork.' };
  return { region, reason: null };
}

const clamp = (v: number) => Math.max(0, Math.min(SCALE, Math.round(v)));

/** Two corners given as fractions of the image itself (never of its frame or the page). */
export function regionFromCorners(a: [number, number], b: [number, number]): AvicNoteRegion {
  const side = (p: number, q: number) => {
    const from = Math.min(clamp(Math.min(p, q) * SCALE), SCALE - MIN_SIDE);
    return [from, Math.max(MIN_SIDE, clamp(Math.max(p, q) * SCALE) - from)] as const;
  };
  const [x, width] = side(a[0], b[0]);
  const [y, height] = side(a[1], b[1]);
  return { x, y, width, height };
}

export const boxStyle = (r: AvicNoteRegion) =>
  ({ left: `${r.x / 100}%`, top: `${r.y / 100}%`, width: `${r.width / 100}%`, height: `${r.height / 100}%` });

/** Styles that show only ``region`` of a full proof inside a frame, at ``shown`` px for the whole proof's width. */
export function cropStyle(region: AvicNoteRegion, shown: number, ratio: number) {
  const height = shown * ratio;
  return {
    frame: { width: (region.width / SCALE) * shown, height: (region.height / SCALE) * height },
    image: { width: shown, height, maxWidth: 'none', marginLeft: -(region.x / SCALE) * shown, marginTop: -(region.y / SCALE) * height },
  };
}

export interface SizeText { width: string; distance: string }

/** The typed size in the units of its placement. Empty is allowed: the note is then an observation until the size is known. */
export function parseSize(text: SizeText, medium: AvicNotePlacement['medium']): { size: NoteSize | null; reason: string | null } {
  const print = medium === 'print';
  const values = print ? [text.width, text.distance] : [text.width];
  if (values.every((v) => v.trim() === '')) return { size: null, reason: null };
  const [width, distance] = values.map((v) => (v.trim() === '' ? NaN : Number(v)));
  const bad = !Number.isInteger(width) || width <= 0 || (print && (!Number.isInteger(distance) || distance <= 0));
  if (bad) return { size: null, reason: print ? 'Give both the printed width and the viewing distance, in whole mm.' : 'The width on screen is a whole number of CSS px.' };
  return { size: print ? { print_width_mm: width, viewing_distance_mm: distance } : { display_width_css_px: width }, reason: null };
}

/** What the picture on this page stands for. */
export function viewText(view: AvicNoteView): string {
  if (view.basis === 'PREVIEW_ONLY') return 'Preview only: the size in this placement is not known, so no verdict can be given.';
  if (view.basis === 'SCREEN_SIZE') return `Details are shown at their final size, ${view.width_px} px for the whole artwork.`;
  return `Details imitate the print's size seen from its distance (${view.width_px} px for the whole artwork at arm's length). Ink and paper are not imitated.`;
}

export const proofLabel = (p: AvicProofRef) => `${p.asset_id}, version ${p.svg_version}`;
export const proofKey = (p: AvicProofRef) => `${p.asset_id}/${p.svg_version}/${p.preview_version}`;

export function verdictText(review: AvicNoteReview): string {
  const on = proofLabel(review.candidate);
  if (review.status === 'PENDING') return `${on}: waiting for a verdict`;
  if (review.status === 'EXPIRED') return `${on}: no verdict; a newer version replaced it`;
  const by = review.decided_by?.kind === 'AI' ? 'AI reviewer' : review.decided_by?.id ?? 'unknown';
  return `${on}: ${review.status === 'MET' ? 'met' : 'not met'}${review.view.basis === 'SIMULATED_PRINT_SIZE' && by === 'AI reviewer' ? ' at simulated print size' : ''}, decided by ${by}${review.current ? '' : '. Superseded by a newer version'}`;
}

/** The review of exactly this proof, if one was asked for. A verdict on another version is never carried over. */
export const reviewOf = (note: AvicNote, proof: AvicProofRef) =>
  note.reviews.find((r) => proofKey(r.candidate) === proofKey(proof) && r.status !== 'EXPIRED') ?? null;
