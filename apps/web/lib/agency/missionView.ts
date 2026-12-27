import type { MissionCell, MissionNeed, MissionView, MissionWorkItem } from '@amc/shared';
import type { AgencySection } from '../stores/agencyStore';
import type { Tone } from './status';

// How the mission view's fixed vocabulary reads on screen. The words come from here; the facts come from the server.

export const CELL_WORDS: Record<MissionCell['state'], { label: string; tone: Tone }> = {
  YES: { label: 'Yes', tone: 'success' },
  NO: { label: 'No', tone: 'neutral' },
  WAITING: { label: 'Waiting', tone: 'warning' },
  PROBLEM: { label: 'Problem', tone: 'danger' },
  NOT_NEEDED: { label: 'Not needed', tone: 'neutral' },
  NOT_RECORDED: { label: 'Not recorded', tone: 'info' },
};

export const KIND_WORDS: Record<MissionWorkItem['kind'], string> = {
  BRIEF: 'Brief', TASK: 'Task', FILE: 'File', ACTION: 'Action', POST: 'Scheduled post', COUNCIL: 'Mission Council', LAUNCH: 'Launched work', DECISION: 'Decision',
};

const NEED_WORDS: Record<MissionNeed, [one: string, many: string]> = {
  CHECK_OUTCOME: ['outcome to check', 'outcomes to check'],
  DECIDE: ['decision waiting', 'decisions waiting'],
  FIX: ['thing to fix', 'things to fix'],
  CONTINUE: ['step ready to continue', 'steps ready to continue'],
};
const NEED_ORDER: readonly MissionNeed[] = ['CHECK_OUTCOME', 'DECIDE', 'FIX', 'CONTINUE'];

export function needSummary(counts: MissionView['counts']): string {
  const parts = NEED_ORDER.filter((n) => counts[n] > 0).map((n) => `${counts[n]} ${NEED_WORDS[n][counts[n] === 1 ? 0 : 1]}`);
  return parts.length ? parts.join(', ') : 'Nothing is waiting on a person';
}

export type Place = { kind: 'section'; section: AgencySection } | { kind: 'link'; href: string };

/** Where the work can really be done. Files, rights and the calendar live in Mission Control, so those are links that name the project. */
export function placeOf(section: MissionWorkItem['section'], projectId: string): Place {
  if (section !== 'workspace') return { kind: 'section', section };
  return { kind: 'link', href: `/mission-control?mode=projects&project=${encodeURIComponent(projectId)}` };
}
