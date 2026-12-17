/**
 * Which way a trace or a conversation is shown — the chat-shaped Conversation view or the
 * Detailed one (table / timeline) — and where that choice lives. Plain module (no "use client"):
 * the server page hands the URL value down and the client hook resolves the rest.
 *
 * Precedence: the URL (`?view=`), then this browser's stored choice, then a default.
 */

export type ViewMode = "conversation" | "detailed";
export type DetailTab = "table" | "timeline";
export type TraceView = { mode: ViewMode; tab: DetailTab };

export const MODE_KEY = "tracely.traceView.mode";

/** localStorage items the app writes as it is used: the trace table's prefs (written the first
 *  time a table mounts), the Enlarge toggle, the onboarding quest (written on the first app
 *  page). Any of them means this browser used Tracely before the switch existed. They belong
 *  to other modules; spelled out here because this module must stay importable from a Server
 *  Component and from the inline script below. */
const WIDE_ITEM = "tracely.traceView.wide";
const TABLE_PREFS_ITEM = "tracely.traceTable.prefs";
const QUEST_ITEM = "tracely_quest_v1";
const USED_BEFORE = [QUEST_ITEM, TABLE_PREFS_ITEM, WIDE_ITEM];

type Store = Pick<Storage, "getItem">;

/** `?view=` → a view. `timeline` is the detailed view's second tab and predates the switch, so
 *  it keeps working; anything unknown is no choice at all (a stale link is not an error). */
export function viewFromParam(param: string | null | undefined): TraceView | null {
  if (param === "conversation") return { mode: "conversation", tab: "table" };
  if (param === "detailed" || param === "table") return { mode: "detailed", tab: "table" };
  if (param === "timeline") return { mode: "detailed", tab: "timeline" };
  return null;
}

export function paramFromView(view: TraceView): string {
  if (view.mode === "conversation") return "conversation";
  return view.tab === "timeline" ? "timeline" : "detailed";
}

export function storedMode(store: Store | null): ViewMode | null {
  try {
    const v = store?.getItem(MODE_KEY);
    return v === "conversation" || v === "detailed" ? v : null;
  } catch {
    return null; // storage blocked (private mode, sandboxed frame)
  }
}

/** Has this browser used Tracely before? Then the detailed view is what its user knows, and
 *  it stays their default. */
export function usedBefore(store: Store | null): boolean {
  try {
    return !!store && USED_BEFORE.some((item) => store.getItem(item) != null);
  } catch {
    return false;
  }
}

/** The default when nothing was chosen: detailed for a browser that already used Tracely,
 *  conversation for a new one — the view a beginner can read. */
export function defaultMode(store: Store | null): ViewMode {
  return usedBefore(store) ? "detailed" : "conversation";
}

/**
 * `defaultMode`, decided ONCE and written down — as an inline script in the root layout, so it
 * runs on the first page this browser ever loads, before React hydrates and before anything
 * else writes to storage. Later is too late: by the time a trace page mounts, the list's table
 * and the onboarding quest have already left the very items that mark a browser as "used
 * before", and every new user would look like an existing one.
 */
export const PIN_DEFAULT_SCRIPT =
  `try{var s=localStorage,k=${JSON.stringify(MODE_KEY)};if(s.getItem(k)==null)s.setItem(k,` +
  `${JSON.stringify(USED_BEFORE)}.some(function(i){return s.getItem(i)!=null})?"detailed":"conversation")}catch(e){}`;

export type ViewSource = "url" | "stored" | "default";

export function resolveView(
  param: string | null | undefined,
  store: Store | null,
): { view: TraceView; source: ViewSource } {
  const fromUrl = viewFromParam(param);
  if (fromUrl) return { view: fromUrl, source: "url" };
  const stored = storedMode(store);
  if (stored) return { view: { mode: stored, tab: "table" }, source: "stored" };
  return { view: { mode: defaultMode(store), tab: "table" }, source: "default" };
}

/** `href` with `?view=` set to this view, other parameters and the hash kept. Works on a path
 *  or a full URL; this is what makes a copied address open the way its sender saw it. */
export function hrefWithView(href: string, view: TraceView): string {
  const hashAt = href.indexOf("#");
  const hash = hashAt >= 0 ? href.slice(hashAt) : "";
  const rest = hashAt >= 0 ? href.slice(0, hashAt) : href;
  const queryAt = rest.indexOf("?");
  const path = queryAt >= 0 ? rest.slice(0, queryAt) : rest;
  const qs = new URLSearchParams(queryAt >= 0 ? rest.slice(queryAt + 1) : "");
  qs.set("view", paramFromView(view));
  return `${path}?${qs.toString()}${hash}`;
}
