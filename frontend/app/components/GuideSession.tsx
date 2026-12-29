"use client";

import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { workflows, matches } from "@/app/lib/workflows";
import { useTour } from "@/app/lib/tour";
import { incidentDemo } from "@/app/lib/incidentDemo";

const GuideContext = createContext((_goal: string | null) => {});
export const useGuide = () => useContext(GuideContext);
export const guideKey = (demo: boolean, id: string) => (demo ? "demo/" : "workspace/") + id;

/** Only a goal ID is saved, never an agent, trace, vote or action. Ordinary links can
 * advance the guide. Unrelated pages and the other data mode stay uncluttered. */
export function GuideSession({user, project, children}:{
  user?: string | null; project?: string; children: ReactNode;
}) {
  const key = "tracely.guide.v1:" + JSON.stringify([user,project]);
  const path = usePathname();
  const query = useSearchParams();
  const tour = useTour(user);
  const [goal, setGoal] = useState<string | null>(null);
  function save(value: string | null) {
    setGoal(value);
    try {
      if (value) sessionStorage.setItem(key, value);
      else sessionStorage.removeItem(key);
    } catch { /* Still works for client-side navigation. */ }
  }
  useEffect(() => {
    try { setGoal(sessionStorage.getItem(key)); } catch { setGoal(null); }
  }, [key]);
  const demo = query.get("demo") === "1";
  const active = goal ? workflows(demo).find(g => guideKey(demo, g.id) === goal) : undefined;
  const index = active?.steps.findIndex(step => matches(step, path, query)) ?? -1;
  const step = active?.steps[index];
  const previous = active?.steps[index-1];
  const next = active?.steps[index+1];
  const home = demo ? incidentDemo.guide : "/guide";
  const [agent, setAgent] = useState("");
  const selected = !demo && path === "/reliability" && step ? query.get("agent") : null;
  useEffect(() => {
    if (selected !== null) setAgent(selected);
  }, [selected]);
  function destination(href: string) {
    if (!demo && agent && href.startsWith("/reliability?")) {
      return href + "&agent=" + encodeURIComponent(agent);
    }
    return href;
  }
  function start(value: string | null) {
    setAgent("");
    if (tour.at) tour.exit();
    save(value);
  }
  return <GuideContext.Provider value={start}>
    {!tour.at && active && step && <aside aria-label="Task guide" className="mb-5 flex flex-wrap items-center gap-3 rounded-xl border border-signal/25 bg-signal/5 p-4 text-sm">
      <div className="min-w-0 flex-1 basis-72" aria-live="polite">
        <p className="text-xs font-medium text-signal">{active.title} · {index+1} of {active.steps.length} · {demo?"Demo":"Workspace"}</p>
        <p className="mt-1 leading-relaxed"><strong>{step.title}. </strong>{step.hint}</p>
      </div>
      <div className="flex flex-wrap items-center gap-3">
        {previous && <Link prefetch={false} className="text-fg-muted hover:underline" href={destination(previous.href)}>Back</Link>}
        {next ? <Link prefetch={false} className="btn-ghost" href={destination(next.href)}>Next · {next.title} →</Link>
          : <Link className="btn-ghost" href={home} onClick={()=>save(null)}>Finish guide</Link>}
        <button type="button" className="text-xs text-fg-muted hover:underline" onClick={()=>save(null)}>Exit guide</button>
      </div>
    </aside>}
    {children}
  </GuideContext.Provider>;
}
