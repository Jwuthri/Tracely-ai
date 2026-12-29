"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  hrefWithView,
  MODE_KEY,
  resolveView,
  viewFromParam,
  type DetailTab,
  type TraceView,
  type ViewMode,
} from "./traceViewMode";

function storage(): Storage | null {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

function remember(mode: ViewMode) {
  try {
    storage()?.setItem(MODE_KEY, mode);
  } catch {
    /* storage blocked — the choice lasts for this page only */
  }
}

/**
 * The Conversation | Detailed choice for one trace or conversation page.
 *
 * `urlView` is the page's `?view=` as the server read it. With one, the first render is already
 * right. Without one the choice is in localStorage, which the server cannot see: `view` is
 * `null` until mount, and the caller renders no body for that one frame rather than mounting
 * the wrong view and swapping it.
 *
 * `setMode` is the switch: a click is remembered. A URL is not, and neither is `setTab` —
 * opening someone's link, or looking at one turn's steps, must not change your own default.
 * The address bar always carries the view shown, so copying it shares that view.
 *
 * `switchable: false` is for the places that reuse these views without offering the choice (a
 * share page, an eval recording): always detailed, nothing read from or written to the browser.
 */
export function useTraceView(
  urlView: string | null | undefined,
  switchable = true,
): {
  view: TraceView | null;
  setMode: (mode: ViewMode) => void;
  /** Show the detailed view on this tab. */
  setTab: (tab: DetailTab) => void;
} {
  const [view, setView] = useState<TraceView | null>(() =>
    switchable ? viewFromParam(urlView) : { mode: "detailed", tab: viewFromParam(urlView)?.tab ?? "table" },
  );

  useEffect(() => {
    if (view) return;
    const resolved = resolveView(null, storage());
    // Normally the root layout's script has pinned the default already. If it could not (first
    // load raced, storage was cleared since), pin it here so it does not flip on a later visit.
    if (resolved.source === "default") remember(resolved.view.mode);
    setView(resolved.view);
    // Mount only: after it, `view` changes through setMode / setTab.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // A navigation that keeps this page mounted and names another view (a link to the same
  // conversation with a different `?view=`) is the URL overriding again.
  const mounted = useRef(false);
  useEffect(() => {
    if (!mounted.current) {
      mounted.current = true;
      return;
    }
    const next = switchable ? viewFromParam(urlView) : null;
    if (next) setView(next);
  }, [urlView, switchable]);

  useEffect(() => {
    if (!view || !switchable) return;
    const here = window.location.pathname + window.location.search + window.location.hash;
    const next = hrefWithView(here, view);
    if (next !== here) window.history.replaceState(null, "", next);
  }, [view, switchable]);

  const setMode = useCallback((mode: ViewMode) => {
    remember(mode);
    setView({ mode, tab: "table" }); // either side of the switch also leaves the timeline
  }, []);
  const setTab = useCallback((tab: DetailTab) => setView({ mode: "detailed", tab }), []);

  return { view, setMode, setTab };
}
