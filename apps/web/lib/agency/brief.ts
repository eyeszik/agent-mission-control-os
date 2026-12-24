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

/** The saved version the details were filled in from. The server refuses to replace any other version. */
export interface BriefBase { request: string; version: number }

/** What is being written, kept in this browser so a reload loses nothing. */
export interface BriefDraft { text: string; savedAt: number; form: BriefForm; base: BriefBase | null }

export function draftFrom(raw: string | null): BriefDraft | null {
  if (!raw) return null;
  try {
    const { text, savedAt, form, base } = JSON.parse(raw) as Partial<BriefDraft>;
    return { text: text ?? '', savedAt: savedAt ?? 0, form: { ...EMPTY_FORM, ...form }, base: base ?? null };
  } catch {
    return null;
  }
}

export const isBlank = (form: BriefForm): boolean => Object.values(form).every((v: string) => !v.trim());

type Work = Pick<BriefDraft, 'text' | 'form'>;
export const sameWork = (a: Work, b: Work): boolean => a.text === b.text && JSON.stringify(a.form) === JSON.stringify(b.form);
