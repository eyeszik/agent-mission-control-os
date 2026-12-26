import type { AfExecutionReceipt, AfRecipe, AfRecipeProblem, ArtifactMetadataV2 } from '@amc/shared';

// The server's words for each problem (PROBLEMS in agency/operating_framework/recipes.py); a backend test keeps the two the same.
export const PROBLEM_TEXT: Record<AfRecipeProblem, string> = {
  UNREADABLE: "the recipe file can't be read",
  FILE_CHANGED: "the recipe file was changed after it was brought in",
  OUT_OF_DATE: "the report it rests on has changed, or it was archived",
  PROOF_CHANGED: "the run that proved it is no longer verified, or no longer says the same",
  METHOD_CHANGED: "the check it uses works differently now",
  TOO_OLD: "its proof is more than 365 days old",
  NOT_SHARED: "it may only be used in the project it came from",
  SENDER_WARNING: "the project it came from had marked it rejected, archived or out of date",
};

export const recipeLabel = (r: AfRecipe): string => (r.usable ? (r.proven_here ? 'Proven here' : 'Proven in another project') : "Can't be used");
export const recipeTone = (r: AfRecipe) => (r.usable ? (r.proven_here ? 'success' as const : 'info' as const) : 'warning' as const);
export const problemText = (r: AfRecipe): string => r.problems.map((p) => PROBLEM_TEXT[p]).join('; ');

/** Text files a check can read. Pictures, video, structured data and other packages' recipes are not pages. */
export const isPage = (a: ArtifactMetadataV2): boolean =>
  !a.mime_type || (a.mime_type.startsWith('text/') && !/^text\/(css|csv|vtt)/.test(a.mime_type));

const DIFFERENCE: Record<string, string> = { inputs: 'files read', report_passed: 'check passed' };

/** What to tell the person after a run. A finished run is never described as a pass. */
export function ranMessage(receipt: AfExecutionReceipt): string {
  const verdict = receipt.report_passed ? 'It found no problems.' : 'It found problems; the report is with the project files.';
  const differences = receipt.recipe?.differences.map((d) => `${DIFFERENCE[d.what] ?? d.what}: ${d.here} (recipe: ${d.recipe})`) ?? [];
  const compared = !receipt.recipe ? '' : differences.length ? ` Different from the recipe: ${differences.join('; ')}.` : ' Same kind of files and result as the recipe.';
  return `Check finished and its report is attached. ${verdict}${compared} A second person still has to verify it.`;
}
