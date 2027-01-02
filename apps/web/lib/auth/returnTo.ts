/** Where a person goes after signing in when no page sent them here. */
export const HOME = '/mission-control';

// Only the app's own pages. A sign-in link is easy to forge, so anything else in it is ignored.
const PAGES: ReadonlySet<string> = new Set([HOME, '/agency', '/framework', '/missions', '/creative', '/repairs']);

function ownPage(address: string, origin: string): string | null {
  try {
    const url = new URL(address, origin);
    return url.origin === origin && PAGES.has(url.pathname) ? `${url.pathname}${url.search}${url.hash}` : null;
  } catch {
    return null;
  }
}

/** The sign-in address that remembers the page the person asked for, with its project and view. */
export function signInAddress(from: Location = window.location): string {
  const page = ownPage(from.href, from.origin);
  return page && page !== HOME ? `/login?next=${encodeURIComponent(page)}` : '/login';
}

/** The page to open after signing in. An address outside the app opens Mission Control. */
export function addressAfterSignIn(from: Location = window.location): string {
  return ownPage(new URLSearchParams(from.search).get('next') ?? HOME, from.origin) ?? HOME;
}
