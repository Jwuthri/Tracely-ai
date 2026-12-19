// Which saved workspace a request may name. Pure (no server-only import) so vitest can load it.
import type { AuthMode } from "./types";

// The Clerk org that was active when the user picked the saved workspace ("" for a personal
// session). Clerk mode only: the backend lets a Clerk session enter a Clerk org's workspace only
// when that org is in the verified token, so a workspace picked under another org would 403.
export const ACTIVE_PROJECT_ORG_COOKIE = "tracely_project_org";

/**
 * The `X-Tracely-Project` to send, or null to let the backend pick the session's own workspace.
 *
 * In Clerk mode the saved workspace is forwarded only while the token still names the org it was
 * picked under. After a switch to another Clerk org (or a removal from the old one) the stale
 * choice would 403 every request, `/auth/me` included, so it is left out instead; switching back
 * restores it. A choice saved before this cookie existed has no org and is left out once.
 */
export function forwardedProject(
  mode: AuthMode,
  savedProject: string | undefined,
  savedOrg: string | undefined,
  tokenOrg: string | null | undefined,
): string | null {
  if (!savedProject) return null;
  if (mode !== "clerk") return savedProject;
  return savedOrg !== undefined && savedOrg === (tokenOrg ?? "") ? savedProject : null;
}

/** True when the active Clerk org moved after the page loaded (null = personal session). */
export function orgChanged(atLoad: string | null, now: string | null): boolean {
  return atLoad !== now;
}
