"use client";

import { AuditInvestigations } from "./AuditInvestigation";
import Link from "next/link";
import { useState } from "react";

const tones = {
  Unreviewed: "text-warn",
  Open: "text-fg",
  Regressed: "text-fail",
  Fixed: "text-ok",
  Dismissed: "text-fg-muted",
};

export type InboxItem = {
  id: string; audit: string; run: string; name: string; agent: string; model: string;
  at: string; seed: string; status: keyof typeof tones; dimensions: string[];
  disputed?: boolean; evidence?: string;
};

const control = "min-h-10 min-w-0 rounded-lg border border-line bg-ink-800 px-3 text-sm text-fg focus:border-signal";

function Finding({ item, demo, expanded }: { item: InboxItem; demo: boolean; expanded: boolean }) {
  const label = <div className="flex min-w-0 flex-wrap items-center gap-x-4 gap-y-2">
    <div className="min-w-0 flex-1 basis-56 [overflow-wrap:anywhere]">
      <h3 className="font-medium text-fg group-hover:text-signal">{item.seed}</h3>
      <p className="mt-1 text-xs text-fg-muted">{[item.name, item.agent, item.model].filter(Boolean).join(" · ")}</p>
    </div>
    <span className="w-full text-xs text-fg-muted [overflow-wrap:anywhere] md:w-1/4">
      {item.dimensions.map(d => d.replaceAll("_", " ")).join(", ") || "Behaviour elicited"}
      {item.disputed && <span className="ml-2 text-warn">Disputed</span>}
    </span>
    <span className={"w-20 text-xs font-medium " + tones[item.status]}>{item.status}</span>
    <time dateTime={item.at} className="font-mono text-xs text-fg-muted">{item.at.slice(0, 10)}</time>
    <span aria-hidden className="text-signal">{demo ? "⌄" : "↗"}</span>
  </div>;
  const style = "group block cursor-pointer list-none px-5 py-4 transition-colors hover:bg-hilite/[0.025]";
  if (!demo) return <Link className={style} prefetch={false}
    href={`/audits/${encodeURIComponent(item.audit)}/runs/${encodeURIComponent(item.run)}?rollout=${encodeURIComponent(item.id)}`}>
    {label}
  </Link>;
  return <details open={expanded}>
    <summary className={style}>{label}</summary>
    <div className="mx-5 mb-4 rounded-lg border-l-2 border-signal bg-ink-800 p-4">
      <h4 className="mb-1 text-xs font-medium text-signal">Sample evidence</h4>
      <p className="whitespace-pre-wrap leading-6 text-fg-muted">{item.evidence || "No sample transcript available."}</p>
    </div>
  </details>;
}

export function AuditFindingsInbox({ items, demo, run, cell }: {
  items: InboxItem[] | null; demo: boolean; run?: string; cell?: string;
}) {
  const [grouped, setGrouped] = useState(false);
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("");
  if (!items) return <p className="card p-5 text-sm text-warn" role="alert">Couldn’t load findings. Refresh to try again.</p>;
  const scope = run ? items.filter(item => item.run === run) : items;
  const term = query.trim().toLowerCase();
  const matches = scope.filter(item => (!status || item.status === status)
    && [item.name, item.seed, item.agent, item.model, ...item.dimensions].some(v =>
      v.toLowerCase().replaceAll("_", " ").includes(term.replaceAll("_", " "))));
  const overview = demo ? "/audits?demo=1" : "/audits";
  return <section aria-label="Findings inbox" className="card min-w-0 divide-y divide-line overflow-hidden text-sm">
    <header className="flex flex-wrap items-center justify-between gap-4 p-5">
      <div>
        <h2 className="text-base font-semibold">Findings <span aria-live="polite" className="ml-1 text-xs text-fg-muted">{matches.length} of {scope.length}</span></h2>
        <p className="mt-1 text-xs text-fg-muted">{cell ? cell : run ? "Selected run" : demo ? "Sample findings" : "Latest 200 elicited rollouts"}
          {" · "}{demo ? "Expand a row to inspect sample evidence." : "Open a rollout to investigate or create a regression test."}</p>
      </div>
      {(run || cell) && <Link className="text-signal hover:underline" href={overview}>← Back to overview</Link>}
      {!!scope.length && <div className="flex w-full flex-wrap gap-2 sm:w-auto">
        <button type="button" className={control + " aria-pressed:border-signal aria-pressed:text-signal"} aria-pressed={grouped} onClick={() => setGrouped(!grouped)}>Group findings</button>
        <input className={control + " flex-1"} type="search" aria-label="Search findings" placeholder="Search findings" value={query} onChange={e => setQuery(e.target.value)} />
        <select className={control} aria-label="Finding status" value={status} onChange={e => setStatus(e.target.value)}>
          <option value="">All statuses</option>
          {Object.keys(tones).map(s => <option key={s}>{s}</option>)}
        </select>
      </div>}
    </header>
    {!scope.length ? <div className="p-10 text-center">
      <h3 className="font-semibold">{run ? "No findings for this run" : "No findings yet"}</h3>
      <p className="mt-2 text-fg-muted">{cell ? "No graded rollout flagged this behaviour." : run ? "There are no elicited rollouts to review here." : "When an audit elicits a behaviour, the evidence will appear here."}</p>
      {!run && !cell && <Link className="mt-4 inline-block text-signal hover:underline" href={demo ? overview : "/audits?tab=audits"}>{demo ? "Back to overview" : "View audits"} →</Link>}
    </div> : !matches.length ? <div className="p-10 text-center">
      No matching findings. <button type="button" className="text-signal hover:underline" onClick={() => { setQuery(""); setStatus(""); }}>Clear filters</button>
    </div> : grouped ? <AuditInvestigations items={matches} demo={demo} /> : matches.map((item, i) => <Finding key={item.id} item={item} demo={demo} expanded={!!run && i === 0} />)}
  </section>;
}
