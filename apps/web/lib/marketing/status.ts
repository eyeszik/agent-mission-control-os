import type { MarketingRoute } from '@amc/shared';

/** What each routing outcome means for the person asking, and what to do next. */
export const ROUTE_EXPLANATION: Record<MarketingRoute['status'], string> = {
  SELECTED: 'These methods match the objective.',
  NO_MATCH: 'No marketing method matches this. Describe the marketing task in a sentence or two.',
  MISSING_INPUT: 'The best match needs information that has not been supplied.',
  IDENTITY_NOT_APPROVED: 'The best match writes in a brand voice. Choose a brand whose genome has been approved.',
  NO_ELIGIBLE_METHOD: 'The best match is outside what this role may do. Choose another role.',
};
