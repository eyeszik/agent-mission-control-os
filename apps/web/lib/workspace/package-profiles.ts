import type { PackageProfile } from '@amc/shared';

/** What each package type holds. A backend test keeps labels and descriptions the same as `package_profiles.PROFILES`. */
export const PACKAGE_PROFILES: Record<PackageProfile, { label: string; holds: string }> = {
  everything: { label: "Everything", holds: "every file of the project" },
  brand_environment: { label: "Brand environment", holds: "every file of the project, with context files for people and AI tools" },
  style_guide: { label: "Style guide", holds: "the brand guidelines and the logo files they use" },
  design_system: { label: "Design system", holds: "design tokens, component specifications and icons, with context files" },
  brand_reuse: { label: "Brand for reuse", holds: "the approved brand, its logo files and saved recipes, with context files" },
};

export const PROFILE_IDS = Object.keys(PACKAGE_PROFILES) as PackageProfile[];
export const packageFileName = (scope: 'approved' | 'working', profile: PackageProfile): string =>
  `project-${scope}${profile === 'everything' ? '' : `-${profile}`}.zip`;
