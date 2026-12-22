import type { MarketingRoute } from '@amc/shared';

/** What each routing outcome means for the person asking, and what to do next. */
export const ROUTE_EXPLANATION: Record<MarketingRoute['status'], string> = {
  SELECTED: 'These methods match the objective.',
  NO_MATCH: 'No marketing method matches this. Describe the marketing task in a sentence or two.',
  MISSING_INPUT: 'The best match needs information that has not been supplied.',
  IDENTITY_NOT_APPROVED: 'The best match writes in a brand voice. Choose a brand whose genome has been approved.',
  NO_ELIGIBLE_METHOD: 'The best match is outside what this role may do. Choose another role.',
};

const GUIDANCE_LABEL: Record<string, string> = {
  APPLIED: 'procedure used',
  NOT_APPLIED_DEGRADED: 'not used: no model output',
  SOURCE_UNAVAILABLE: 'not used: procedure text not configured',
};

/** Any status that is not listed still reads as not used. */
export function guidanceLabel(status: string): string {
  return GUIDANCE_LABEL[status] ?? `not used: ${status.replaceAll('_', ' ').toLowerCase()}`;
}
