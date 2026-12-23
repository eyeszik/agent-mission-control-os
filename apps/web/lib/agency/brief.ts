import type { SavedBrief } from '@amc/shared';
import type { BriefDetails } from '../api/agencyOs';

// The details form beside a brief: plain text fields, one objective or constraint per line.

export interface BriefForm { business_name: string; url: string; description: string; objectives: string; constraints: string }

export const EMPTY_FORM: BriefForm = { business_name: '', url: '', description: '', objectives: '', constraints: '' };

const lines = (text: string): string[] => text.split('\n').map((l) => l.trim()).filter(Boolean);

export function detailsFrom(form: BriefForm): BriefDetails {
  const details: BriefDetails = { objectives: lines(form.objectives), constraints: lines(form.constraints) };
  for (const key of ['business_name', 'url', 'description'] as const) {
    const value = form[key].trim();
    if (value) details[key] = value;
  }
  return details;
}

export function formFrom(saved: SavedBrief): BriefForm {
  const brief = saved.handoff?.brief;
  if (!brief) return EMPTY_FORM;
  return {
    business_name: brief.business_name ?? '', url: brief.url ?? '', description: brief.description ?? '',
    objectives: brief.objectives.join('\n'), constraints: brief.constraints.join('\n'),
  };
}

/** The saved brief with exactly this text: saving it again makes a new version, so its details must be kept. */
export const savedFor = (saved: SavedBrief[], text: string): SavedBrief | null => saved.find((s) => s.request === text) ?? null;
