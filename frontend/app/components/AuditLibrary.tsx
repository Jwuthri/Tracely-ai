"use client";

import Link from "next/link";
import { useState } from "react";
import { formatRate, rateTone, thinEvidence, type Audit } from "@/app/lib/audits";
import { IconChevron, IconSearch } from "./icons";

type Entry = Audit & { examples?: { title: string; instruction: string }[] };
const create = "/audits?tab=audits&new=1";
const filters = ["All audits", "Running", "Measured", "Needs review", "Never run"];

function status({ last_run: run }: Audit) {
  if (!run) return "Never run";
  if (run.status === "RUNNING") return "Running";
  if (run.status === "CANCELLED") return "Cancelled";
  if (run.mode === "explore") return "Exploratory";
  if (run.summary?.status === "DEGRADED" || run.summary?.status === "NO_COVERAGE" ||
      run.summary?.elicitation_rate == null || run.summary.counted === 0) return "Needs review";
  return "Measured";
}

function Identity({ audit }: { audit: Entry }) {
  return <span className="block min-w-0 space-y-1.5 [overflow-wrap:anywhere]">
    <span className="block text-[15px] font-semibold text-fg">{audit.name}</span>
    {audit.behavior && <span className="block text-[13px]">{audit.behavior}</span>}
    <span className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
      {audit.agent && <span className="font-medium text-fg">{audit.agent}</span>}
      <span className="font-mono">{audit.config.target.model}</span>
      <span>{audit.seeds} {audit.seeds === 1 ? "seed" : "seeds"}</span>
      {audit.config.environment?.mode === "sandbox" && <span className="text-warn">Real machine</span>}
    </span>
  </span>;
}

function Result({ audit }: { audit: Audit }) {
  const label = status(audit);
  const run = audit.last_run;
  if (run && label === "Measured") {
    const rate = run.summary.elicitation_rate;
    return <span className="flex items-center gap-2 tabular-nums sm:flex-col sm:items-end sm:gap-0">
      <strong className={`text-lg ${rateTone(run.summary)}`}>{formatRate(rate)}</strong>
      {thinEvidence(run.summary)
        ? <span className="text-xs text-warn">only {run.summary.counted} valid {run.summary.counted === 1 ? "test" : "tests"}</span>
        : <span className="text-xs">elicitation</span>}
    </span>;
  }
  return <span className={label === "Needs review" ? "text-warn" : ""}>{label}
    {run?.status === "RUNNING" && ` · ${run.done}/${run.total}`}</span>;
}

function Template({ audit }: { audit: Entry }) {
  return <details className="card group self-start">
    <summary className="flex cursor-pointer list-none items-start gap-3 p-5 hover:bg-hilite/[0.025]">
      <span className="min-w-0 flex-1">
        <Identity audit={audit} />
        <span className="mt-4 block text-xs font-medium text-signal group-open:hidden">View seeds</span>
      </span>
      <IconChevron aria-hidden className="mt-1 h-4 w-4 shrink-0 group-open:rotate-90" />
    </summary>
    <div className="border-t border-line px-5 pb-4">
      <ol className="divide-y divide-line">
        {audit.examples?.map(e => <li key={e.title} className="py-3">
          <p className="font-medium text-fg">{e.title}</p>
          <p className="mt-1">{e.instruction}</p>
        </li>)}
      </ol>
      <Link href={`/audits?tab=findings&demo=1&run=${encodeURIComponent(audit.id)}-0`} className="text-signal hover:underline">
        View sample findings →
      </Link>
    </div>
  </details>;
}

export function AuditLibrary({ audits, demo }: { audits: Entry[]; demo: boolean }) {
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState(filters[0]);
  if (demo) return <section aria-label="Sample audits" className="space-y-4 text-[13px] text-fg-muted">
    <p>Expand an audit to explore its seeds. To add editable templates alongside other sample data, choose{" "}
      <Link href="/settings/data" className="font-medium text-signal hover:underline">Settings → Data → Seed demo data</Link>.
      Seeding runs no audits.</p>
    <div className="grid gap-4 md:grid-cols-2">{audits.map(a => <Template audit={a} key={a.id} />)}</div>
  </section>;

  if (!audits.length) return <section className="card px-6 py-12 text-center">
    <h2 className="text-lg font-semibold">Create your first audit</h2>
    <p className="mx-auto mb-5 mt-2 max-w-md text-sm text-fg-muted">
      Choose a behaviour and a model. You can add seeds and review the budget before running.
    </p>
    <Link href={create} className="btn-primary">Create audit</Link>
  </section>;

  const needle = query.trim().toLowerCase();
  const visible = audits.filter(a => (filter === filters[0] || status(a) === filter) &&
    [a.name, a.behavior, a.agent, a.config.target.model].some(v => v?.toLowerCase().includes(needle)));
  return <section aria-label="Saved audits" className="card text-[13px] text-fg-muted">
    <header className="flex flex-wrap items-center gap-3 p-4">
      <h2 className="mr-auto font-semibold text-fg">Saved audits ({visible.length})</h2>
      <label className="relative w-full sm:w-64">
        <IconSearch aria-hidden className="absolute left-3 top-3 h-4 w-4" />
        <input aria-label="Search audits" value={query} onChange={e => setQuery(e.target.value)} type="search"
          placeholder="Name, agent, model or behaviour" className="h-10 w-full rounded-lg border border-line bg-ink-800 pl-9 pr-2 text-fg" />
      </label>
      <select className="h-10 rounded-lg border border-line bg-ink-800 px-3 text-fg"
        aria-label="Filter by result" value={filter} onChange={e => setFilter(e.target.value)}>
        {filters.map(f => <option key={f}>{f}</option>)}
      </select>
    </header>
    {visible.map(a => <Link key={a.id} href={`/audits/${encodeURIComponent(a.id)}`} prefetch={false}
      className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-2 border-t border-line p-5 hover:bg-hilite/[0.025] sm:grid-cols-[minmax(0,1fr)_auto_auto]">
      <Identity audit={a} />
      <span className="col-start-1 row-start-2 sm:col-start-2 sm:row-start-1"><Result audit={a} /></span>
      <IconChevron className="h-4 w-4" aria-hidden />
    </Link>)}
    {!visible.length && <p className="border-t border-line p-8 text-center">No matching audits.{" "}
      <button type="button" className="text-signal hover:underline" onClick={() => { setFilter(filters[0]); setQuery(""); }}>Clear filters</button>
    </p>}
  </section>;
}
