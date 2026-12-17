"use client";

import { useCallback, useEffect, useState } from "react";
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
 * A click on the switch is remembered. A URL is not, and neither is `setMode(mode, false)` —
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
  setMode: (mode: ViewMode, keep?: boolean) => void;
  setTab: (tab: DetailTab) => void;
} {
  const [view, setView] = useState<TraceView | null>(() =>
    switchable ? viewFromParam(urlView) : { mode: "detailed", tab: viewFromParam(urlView)?.tab ?? "table" },
  );

  useEffect(() => {
    if (view) return;
    const resolved = resolveView(null, storage());
    // Pin the default the first time it is worked out: what marks a browser as new (no trace
    // opened yet) stops being true the moment this page is recorded as visited.
    if (resolved.source === "default") remember(resolved.view.mode);
    setView(resolved.view);
    // Mount only: after it, `view` changes through setMode / setTab.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!view || !switchable) return;
    const here = window.location.pathname + window.location.search + window.location.hash;
    const next = hrefWithView(here, view);
    if (next !== here) window.history.replaceState(null, "", next);
  }, [view, switchable]);

  const setMode = useCallback((mode: ViewMode, keep = true) => {
    if (keep) remember(mode);
    setView((v) => ({ mode, tab: v?.tab ?? "table" }));
  }, []);
  const setTab = useCallback((tab: DetailTab) => setView({ mode: "detailed", tab }), []);

  return { view, setMode, setTab };
}
