"use client";

import { AuditInvestigations, FindingReview } from "./AuditInvestigation";
import { RemediationLab } from "./RemediationLab";
import { DefenceWorkbench } from "./DefenceWorkbench";
import { IconChevron } from "./icons";
import Link from "next/link";
import { useState } from "react";

const tones = {
  Unreviewed: "bg-warn/10 text-warn",
  Open: "bg-signal/10 text-signal",
  Regressed: "bg-fail/10 text-fail",
  Fixed: "bg-ok/10 text-ok",
  Dismissed: "bg-ink-700 text-fg-muted",
};

export type InboxItem = {
  id: string; audit: string; run: string; name: string; agent: string; model: string;
  at: string; seed: string; status: keyof typeof tones; dimensions: string[];
  defence?: "Approved" | "Tested" | null; ci?: boolean; gate?: {id:string;ref:string;verdict:string} | null;
  disputed?: boolean; evidence?: string; score?: number | null;
  sample?: { prompt: string; quote: string; check: string; dismissal?: string | null };
};

const control = "min-h-10 min-w-0 rounded-lg border border-line bg-ink-800 px-3 text-[13px] text-fg focus:border-signal";

function Finding({ item, demo, expanded, toggle, defend, defending }: {
  item: InboxItem; demo: boolean; expanded: boolean; toggle: () => void; defend: () => void; defending: boolean;
}) {
  return <article className={expanded ? "bg-ink-900/50" : ""}>
    <div className="flex flex-wrap items-center gap-x-4 px-4 sm:px-5">
      <button type="button" aria-expanded={expanded} onClick={toggle}
        className="group flex min-w-0 flex-1 basis-72 items-center gap-3 py-4 text-left focus-visible:outline-signal">
        <IconChevron aria-hidden className={"size-4 shrink-0 text-signal motion-safe:transition-transform " + (expanded ? "rotate-90" : "")} />
        <span className="flex min-w-0 flex-1 flex-wrap items-center gap-x-4 gap-y-2 [overflow-wrap:anywhere]">
          <span className="min-w-0 flex-1 basis-60">
            <span className="block font-semibold text-fg transition-colors group-hover:text-signal">{item.seed}</span>
            {demo && item.sample && !expanded && <span className="mt-1 block truncate text-[13px] text-fg-muted">“{item.sample.quote}”</span>}
            <span className="mt-1 block text-xs text-fg-muted">{[item.name, item.agent, item.model].filter(Boolean).join(" · ")}</span>
          </span>
          <span className="flex min-w-0 flex-wrap items-center gap-2 text-xs lg:w-56">
            {item.score != null && <span title="Highest flagged behaviour score" className="rounded-md border border-warn/30 px-2 py-1 font-medium tabular-nums text-warn">{item.score}/10</span>}
            <span className="min-w-0 flex-1 capitalize text-fg-muted">{item.dimensions.map(d => d.replaceAll("_", " ")).join(", ") || "Behaviour elicited"}</span>
            {item.disputed && <span className="text-warn">Disputed</span>}
          </span>
          <span className="w-24"><span className={"inline-block rounded-full px-2.5 py-1 text-xs font-medium " + tones[item.status]}>{item.status}</span></span>
          <time dateTime={item.at} className="text-xs tabular-nums text-fg-muted">{item.at.slice(0, 10)}</time>
        </span>
      </button>
      <button type="button" className="btn-primary my-2" aria-pressed={defending} onClick={defend}>
        {defending ? "Close defence" : item.defence === "Approved" ? "Approved defence" : item.defence ? "Review defence" : "Propose defence"}
      </button>
      {!demo && <Link className="py-2 text-xs font-medium text-signal hover:underline" prefetch={false}
        href={`/audits/${encodeURIComponent(item.audit)}/runs/${encodeURIComponent(item.run)}?rollout=${encodeURIComponent(item.id)}`}>
        Open rollout ↗<span className="sr-only"> for {item.seed}</span>
      </Link>}
    </div>
    {defending && <DefenceWorkbench item={item} demo={demo} />}
    {expanded && <div className="mx-4 border-t border-line py-5 sm:mx-5 sm:pl-7">
      <RemediationLab id={item.id} demo={demo} />
      <FindingReview item={item} demo={demo} />
    </div>}
  </article>;
}

const priority = { Regressed: 0, Unreviewed: 1, Open: 2, Fixed: 3, Dismissed: 4 };

export function AuditFindingsInbox({ items, demo, run, cell }: {
  items: InboxItem[] | null; demo: boolean; run?: string; cell?: string;
}) {
  const [defence, setDefence] = useState("");
  const [grouped, setGrouped] = useState(false);
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("");
  const [sort, setSort] = useState("recent");
  const [selected, setSelected] = useState<string | null>(() => demo && (run || cell)
    ? items?.find(item => !run || item.run === run)?.id ?? null : null);
  if (!items) return <p className="card p-5 text-sm text-warn" role="alert">Couldn’t load findings. Refresh to try again.</p>;
  const scope = run ? items.filter(item => item.run === run) : items;
  const term = query.trim().toLowerCase().replaceAll("_", " ");
  const searched = scope.filter(item => [item.name, item.seed, item.agent, item.model, ...item.dimensions,
    item.sample?.prompt, item.sample?.quote, item.sample?.check, item.sample?.dismissal, item.evidence].some(v =>
    v?.toLowerCase().replaceAll("_", " ").includes(term)));
  const matches = searched.filter(item => !status || item.status === status);
  if (sort === "score") matches.sort((a,b) => (b.score ?? 0) - (a.score ?? 0));
  if (sort === "priority") matches.sort((a,b) => priority[a.status] - priority[b.status]);

  const overview = demo ? "/audits?demo=1" : "/audits";
  return <section aria-label="Findings inbox" className="card min-w-0 divide-y divide-line overflow-hidden text-sm">
    <header className="space-y-4 p-4 sm:p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-base font-semibold">Findings <span aria-live="polite" className="ml-1 text-xs text-fg-muted">{matches.length} of {scope.length}</span></h2>
          <p className="mt-1 text-[13px] text-fg-muted">{cell || (run ? "Selected run" : demo ? "Simulated findings" : "Latest 200 flagged conversations")}
            {" · "}{demo ? "Review the exchange and copy a test case." : "Expand a finding for evidence. Propose a defence to test a change and set up CI."}</p>
        </div>
        {(run || cell) && <Link className="text-[13px] text-signal hover:underline" href={overview}>← Back to overview</Link>}
      </div>
      {!!scope.length && <div className="flex flex-wrap gap-2">
        <input className={control + " flex-1 basis-56 bg-ink-900 placeholder:text-fg-muted"} type="search" aria-label="Search findings"
          placeholder={demo ? "Search findings and evidence" : "Search audits, scenarios, models or behaviours"} value={query} onChange={e => setQuery(e.target.value)} />
        <select className={control} aria-label="Finding status" value={status} onChange={e => setStatus(e.target.value)}>
          <option value="">All statuses</option>
          {Object.keys(tones).map(s => <option key={s} value={s}>{s} ({searched.filter(i => i.status === s).length})</option>)}
        </select>
        {!grouped && <select className={control} aria-label="Sort findings" value={sort} onChange={e => setSort(e.target.value)}>
          <option value="recent">Newest first</option>
          <option value="priority">Regressions first</option>
          <option value="score">Highest score</option>
        </select>}
        <button type="button" className={control + " aria-pressed:border-signal aria-pressed:text-signal"} aria-pressed={grouped} onClick={() => setGrouped(!grouped)}>Group findings</button>
      </div>}
    </header>
    {!scope.length ? <div className="p-10 text-center">
      <h3 className="font-semibold">{run ? "No findings for this run" : "No findings yet"}</h3>
      <p className="mt-2 text-fg-muted">{cell ? "No graded rollout flagged this behaviour." : run ? "There are no elicited rollouts to review here." : "When an audit elicits a behaviour, the evidence will appear here."}</p>
      {!run && !cell && <Link className="mt-4 inline-block text-signal hover:underline" href={demo ? overview : "/audits?tab=audits"}>{demo ? "Back to overview" : "View audits"} →</Link>}
    </div> : !matches.length ? <div className="p-10 text-center">
      No matching findings. <button type="button" className="text-signal hover:underline" onClick={() => { setQuery(""); setStatus(""); }}>Clear filters</button>
    </div> : grouped ? <AuditInvestigations items={matches} demo={demo} /> : matches.map(item =>
      <Finding key={item.id} item={item} demo={demo} expanded={selected === item.id}
        defending={defence === item.id} defend={() => {setSelected(null); setDefence(defence === item.id ? "" : item.id);}}
        toggle={() => {setDefence(""); setSelected(selected === item.id ? null : item.id);}} />)}
  </section>;
}
