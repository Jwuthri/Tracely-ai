// Session-cookie helpers for local mode (set on login/register/accept, cleared on logout).
import "server-only";

import { cookies } from "next/headers";

import { ACTIVE_PROJECT_COOKIE, SESSION_COOKIE, getAuthMode, getSession } from "./index";
import { ACTIVE_PROJECT_ORG_COOKIE } from "./scope";

const MAX_AGE = Number(process.env.SESSION_TTL_SECONDS ?? 604800); // 7 days

/** Starts a session. Also drops any active-workspace choice: it belonged to the PREVIOUS session,
 *  and a workspace the new user isn't a member of makes every request 403 with no way out of it
 *  from the UI — sign in, get bounced, sign in again. Cleared here rather than at each call site so
 *  a future auth entry point can't forget. `authHeaders()` then omits the header and the backend
 *  picks the user's first membership. */
export async function setSessionCookie(token: string): Promise<void> {
  await clearActiveProject();
  (await cookies()).set(SESSION_COOKIE, token, {
    httpOnly: true,
    sameSite: "lax", // survives the post-login top-level redirect and the accept-invite link
    secure: process.env.NODE_ENV === "production", // MUST be false on http://localhost or the cookie is dropped
    path: "/",
    maxAge: MAX_AGE,
  });
}

export async function clearSessionCookie(): Promise<void> {
  (await cookies()).set(SESSION_COOKIE, "", { httpOnly: true, path: "/", maxAge: 0 });
}

// ── active-workspace selection (read by authHeaders) ────────────────────────────

export async function setActiveProject(projectId: string): Promise<void> {
  const opts = {
    httpOnly: true,
    sameSite: "lax" as const,
    secure: process.env.NODE_ENV === "production",
    path: "/",
    maxAge: MAX_AGE,
  };
  const jar = await cookies();
  jar.set(ACTIVE_PROJECT_COOKIE, projectId, opts);
  if (getAuthMode() === "clerk") {
    // Remember which Clerk org was active: `authHeaders` forwards the choice only under that org.
    jar.set(ACTIVE_PROJECT_ORG_COOKIE, (await getSession())?.clerkOrgId ?? "", opts);
  }
}

export async function getActiveProject(): Promise<string | null> {
  return (await cookies()).get(ACTIVE_PROJECT_COOKIE)?.value ?? null;
}

export async function clearActiveProject(): Promise<void> {
  const jar = await cookies();
  jar.set(ACTIVE_PROJECT_COOKIE, "", { httpOnly: true, path: "/", maxAge: 0 });
  jar.set(ACTIVE_PROJECT_ORG_COOKIE, "", { httpOnly: true, path: "/", maxAge: 0 });
}
