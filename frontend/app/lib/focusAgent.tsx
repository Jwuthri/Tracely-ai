"use client";

import { createContext, useContext, useState, useEffect, useCallback, type ReactNode } from "react";

type Agent = { slug: string; id?: string };
type Selection = Agent | null;
const Selected = createContext<Selection>(null);
const Remember = createContext<(agent: Selection) => void>(() => {});

// Preferences only affect links to an area's landing page. A deep link always
// wins, and a workspace or user change remounts this boundary before rendering.
export function FocusAgentProvider({ scope, children }: { scope?: string; children: ReactNode }) {
  return <ScopedSelection key={scope} scope={scope}>{children}</ScopedSelection>;
}

function ScopedSelection({ scope, children }: { scope?: string; children: ReactNode }) {
  const [agent, set] = useState<Selection>(null);
  const key = scope && "tracely.focus.v1." + scope;
  useEffect(() => {
    if (!key) return;
    try {
      const saved = JSON.parse(sessionStorage.getItem(key) ?? "null");
      if (typeof saved?.slug === "string" && saved.slug && (!saved.id || typeof saved.id === "string")) {
        set({ slug: saved.slug, id: saved.id });
      }
    } catch { /* Private browsing or an invalid preference. */ }
  }, [key]);

  const remember = useCallback((next: Selection) => {
    set(next);
    if (!key) return;
    try {
      if (next) sessionStorage.setItem(key, JSON.stringify(next));
      else sessionStorage.removeItem(key);
    } catch { /* Keep working in memory. */ }
  }, [key]);

  return <Selected.Provider value={agent}><Remember.Provider value={remember}>
    {children}
  </Remember.Provider></Selected.Provider>;
}

export const useRememberAgent = () => useContext(Remember);
export const useFocusAgent = () => useContext(Selected);

export function focusHref(href: string, agent: Selection) {
  if (!agent) return href;
  if (href === "/traces") return href + "?" + new URLSearchParams(agent.id ? {agent: agent.id} : {agentSlug: agent.slug});
  if (["/reliability", "/audits/playground", "/gates"].includes(href))
    return href + "?" + new URLSearchParams({agent: agent.slug});
  return href;
}
