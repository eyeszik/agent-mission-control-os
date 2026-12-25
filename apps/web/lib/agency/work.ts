// Plain words for the two kinds of work a person records on Projects: research and automation plans.

const REFUSED: Record<string, string> = {
  NO_EXTRACTABLE_CLAIMS: 'it needs at least one full sentence of six words or more',
  DUPLICATE_SOURCE: 'this source is already in the project; choose it under Source instead',
  RIGHTS_PROHIBIT_COPY: 'its owner does not allow copying',
};

export const refusal = (reasons: string[]): string =>
  reasons.map((r) => (r.startsWith('INJECTION:') ? 'it contains wording that tries to give the system instructions' : REFUSED[r] ?? r)).join('; ');

export const reviewed = (accept: boolean, score: number, floor: number): string => {
  if (!accept) return 'Source rejected';
  return score >= floor ? 'Source accepted' : 'Source accepted, but it is too weak to verify an answer alone. Add a second source that says the same.';
};

export interface AutomationPlan { trigger: string; steps: string; approver: string; contacts: string; failure: string }

export const EMPTY_PLAN: AutomationPlan = { trigger: '', steps: '', approver: '', contacts: '', failure: '' };

export const PLAN_FIELDS: { key: keyof AutomationPlan; label: string; hint: string }[] = [
  { key: 'trigger', label: 'What starts it', hint: 'For example: an invoice is seven days late.' },
  { key: 'steps', label: 'Steps, in order', hint: 'One per line.' },
  { key: 'approver', label: 'Who approves what', hint: 'Which steps wait for a person, and who that is.' },
  { key: 'contacts', label: 'Who is contacted', hint: 'What they agreed to and how they opt out. Write “nobody” if it contacts no one.' },
  { key: 'failure', label: 'What happens if a step fails', hint: 'Who is told, and what is undone.' },
];

/** The stored plan. An empty answer is written down as open, so a reader never takes it as decided. */
export const planText = (plan: AutomationPlan): string =>
  PLAN_FIELDS.map((f) => `${f.label}\n${plan[f.key].trim() || 'Not decided yet'}`).join('\n\n');
