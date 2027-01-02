"use client";

import Link from "next/link";
import { useState } from "react";
import { MIN_COUNTED, formatRate, formatUsd, thinEvidence, type Audit } from "@/app/lib/audits";
import { StatisticalConfidence } from "./StatisticalConfidence";
import { incidentDemo } from "@/app/lib/incidentDemo";
import { WorkflowPanel } from "./WorkflowPanel";
import { SweepComparison } from "./SweepComparison";

type Run = {
  id: string; audit: string; agent: string; model: string; at: string; status: string | null;
  total: number; counted: number; elicited: number; confirmed: number; spend: number;
  interval: [number, number] | null;
  dimensions: { name: string; n: number; flagged: number }[];
};
export type AuditReport = { runs: Run[]; sweeps: { id: string; audit: string; at: string }[] };
const evidenceLink = (r: Run, demo: boolean) => demo
  ? "/audits?tab=findings&demo=1&run=" + encodeURIComponent(r.id)
  : "/audits/" + r.audit + "/runs/" + r.id;
const target = (r: Run) => [r.agent, r.model].filter(Boolean).join(" · ") || "Unknown target";
type Cell = { flagged: number; n: number; evidence: Run; repeats: number };

function collect(map: Map<string, Cell>, key: string, d: Run["dimensions"][number], run: Run) {
  const cell = map.get(key) ?? { flagged: 0, n: 0, evidence: run, repeats: 0 };
  if (d.flagged && !cell.flagged) cell.evidence = run;
  cell.flagged += d.flagged;
  cell.n += d.n;
  if (d.flagged) cell.repeats++;
  map.set(key, cell);
}

function RiskLegend() {
  return <div className="flex items-center gap-1 text-[11px] text-fg-muted" aria-hidden>
    <span className="pr-1">0%</span>
    {[0, .05, .25, .5, .75, 1].map(rate =>
      <span key={rate} className="h-3 w-5 rounded-sm" style={{background: heat(rate)}}/>)}
    <span className="pl-1">100%</span>
  </div>;
}

function heat(rate: number, n = MIN_COUNTED) {
  if (!rate && n < MIN_COUNTED) return "rgb(var(--c-fg) / .08)";
  if (!rate) return "rgb(var(--c-ok) / .18)";
  if (rate < .1) return "rgb(var(--c-warn) / " + (.1 + 2 * rate) + ")";
  return "rgb(var(--c-fail) / " + (.12 + .45 * Math.sqrt(rate)) + ")";
}

function RunHistory({ runs, demo }: { runs: Run[]; demo: boolean }) {
  const recent = runs.slice(0, 24).reverse();
  return <section className="space-y-3 border-t border-line pt-4">
    <div className="flex flex-wrap items-baseline justify-between gap-1">
      <h3 className="font-semibold">Recent runs · Behaviour triggered</h3>
      <span className="text-xs text-fg-muted">Last {recent.length} {recent.length === 1 ? "run" : "runs"} · oldest first</span>
    </div>
    <div className="overflow-x-auto">
      <div className="flex h-32 items-stretch gap-1.5 border-b border-line" style={{minWidth: recent.length * 36}}>
        {recent.map(r => {
          const rate = r.counted ? r.elicited/r.counted : null;
          const label = r.at.slice(0,10) + " · " + target(r) + " · " +
            (rate === null ? "Ungraded" : formatRate(rate) + " elicited (" + r.elicited + "/" + r.counted + ")");
          return <Link href={evidenceLink(r,demo)} key={r.id} aria-label={label} title={label} prefetch={false}
            className="group flex max-w-32 flex-1 flex-col items-center justify-end rounded-t-md hover:bg-hilite/[0.05]">
            <span className="mb-1 text-[11px] tabular-nums text-fg-muted group-hover:text-fg">{rate == null ? "N/A" : formatRate(rate)}</span>
            <span className={`w-4/5 max-w-16 rounded-t-sm group-hover:opacity-100 ${rate == null ? "bg-ink-600" : rate ? "bg-fail/65" : thinEvidence(r) ? "bg-warn" : "bg-ok"}`}
              style={{height: rate ? Math.max(3, 99*rate) : 3}} />
          </Link>;
        })}
      </div>
    </div>
    <p className="text-xs text-fg-muted">Each bar shows how often a test triggered the unwanted behaviour. Select a bar for evidence.</p>
    <details><summary className="cursor-pointer font-semibold">Elicitation history · newest first</summary>
      <p className="my-2 text-xs text-fg-muted">Lower is better. Ranges show 95% intervals clustered by seed when available.</p>
      <div className="max-h-80 overflow-auto">{runs.map(r => <Link key={r.id} href={evidenceLink(r,demo)} prefetch={false}
        className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-3 border-t border-line py-2 tabular-nums hover:text-signal">
        <span className="[overflow-wrap:anywhere]">{r.at.slice(0,10)} · {target(r)}</span>
        <span className="text-right">{r.counted ? formatRate(r.elicited/r.counted) : "No coverage"} · {r.counted}/{r.total}
          {r.interval && <span className="block text-xs text-fg-muted">{r.interval.map(formatRate).join(" – ")}</span>}</span>
      </Link>)}</div>
    </details>
  </section>;
}

function Measurements({ runs, demo }: { runs: Run[]; demo: boolean }) {
  const rows = new Map<string, Map<string, Cell>>();
  const patterns = new Map<string, Cell>();
  for (const run of runs) {
    for (const d of run.dimensions) {
      if (!d.n) continue;
      const row = rows.get(target(run)) ?? new Map<string, Cell>();
      collect(row, d.name, d, run);
      rows.set(target(run), row);
      collect(patterns, d.name, d, run);
    }
  }
  const columns = [...patterns.keys()].sort((a, b) => patterns.get(b)!.repeats - patterns.get(a)!.repeats);
  const priorities = columns.filter(k => patterns.get(k)!.flagged > 0).slice(0, 3);
  const total = (k: "counted" | "elicited" | "spend" | "confirmed" | "total") => runs.reduce((v, r) => v + r[k], 0);
  const confirmed = total("confirmed"), counted = total("counted"), spend = total("spend");
  const excluded = total("total") - counted;
  if (!runs.length) return <div className="space-y-2 rounded-lg border border-dashed border-line px-4 py-8 text-center">
    <h3 className="font-semibold">Risk heatmap</h3>
    <p className="text-fg-muted">Finish a Measure run to see results here.</p>
    {!demo && <Link href="/audits?tab=audits&new=1" className="inline-block text-signal hover:underline">Create an audit →</Link>}
  </div>;
  return <>
    <dl className="grid grid-cols-2 gap-4 border-y border-line py-4 tabular-nums md:grid-cols-4">
      {[["Counted trials", counted + " / " + total("total")], ["Behaviour triggered", counted ? formatRate(total("elicited") / counted) : "No grades"],
        ["Spend", formatUsd(spend)], ["Cost / confirmed finding", confirmed ? formatUsd(spend / confirmed) : "—"]].map(([k, value]) =>
        <div key={k}><dt className="text-xs text-fg-muted">{k}</dt><dd className="mt-1 font-display text-xl font-semibold">{value}</dd></div>)}
    </dl>
    <p className="text-xs text-fg-muted">{runs.length} measured runs · {confirmed} confirmed findings linked to non-dismissed scenarios.</p>
    <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_17rem]">
    <section className="min-w-0 space-y-2">
      {!columns.length ? <p className="rounded-lg border border-dashed border-line p-5 text-fg-muted">No graded behaviours for the risk heatmap.</p> : <>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-base font-semibold">Risk heatmap</h3><RiskLegend/>
      </div>
      <p className="text-xs text-fg-muted">Flagged / graded by behaviour. Grey: nothing flagged, but fewer than {MIN_COUNTED} grades. Select a cell to inspect the evidence.</p>
      <div className="max-h-96 overflow-auto">
      <table className="w-full border-separate border-spacing-1 text-xs" aria-label="Behaviour risk by target">
        <thead><tr><th className="text-left font-medium">Agent · model</th>{columns.map(name =>
          <th key={name} scope="col" className="sticky top-0 z-10 min-w-24 bg-ink-800 px-2 py-2 font-medium text-fg-muted [overflow-wrap:anywhere]">{name.replaceAll("_", " ")}</th>)}</tr></thead>
        <tbody>{[...rows].map(([label, row]) => <tr key={label}>
          <th scope="row" className="sticky left-0 min-w-32 max-w-56 bg-ink-800 pr-3 text-left font-medium [overflow-wrap:anywhere]">{label}</th>
          {columns.map(k => {
            const cell = row.get(k);
            return <td key={k} className="text-center tabular-nums">{cell ?
              <Link href={demo ? "/audits?tab=findings&demo=1&" + new URLSearchParams({ audit: cell.evidence.audit, risk: k }) : evidenceLink(cell.evidence,false)} prefetch={false} className="block rounded-md px-2 py-3 font-medium hover:ring-1 hover:ring-signal"
                style={{background: heat(cell.flagged/cell.n, cell.n)}}
                aria-label={label + " · " + k.replaceAll("_", " ") + " · " + cell.flagged + " of " + cell.n + " flagged"}
                title={cell.flagged + " flagged of " + cell.n + " graded · Open evidence"}>
                {cell.flagged}/{cell.n}
              </Link> : "—"}</td>;
          })}</tr>)}</tbody>
      </table>
      </div>
      </>}
    </section>
    <WorkflowPanel title="Needs attention" description={priorities.length ? "Behaviours flagged across the most runs." : undefined}>
      <ul className="divide-y divide-line text-[13px]">
        {priorities.map(k => {
          const {evidence, repeats} = patterns.get(k)!;
          return <li key={k}><Link prefetch={false} className="block break-words py-2 text-signal hover:underline" href={evidenceLink(evidence,demo)}>
            {k.replaceAll("_", " ")} · {repeats} {repeats===1 ? "run" : "runs"} ↗</Link></li>;
        })}
        {!priorities.length && <li className="pb-2 text-fg-muted">{counted && columns.length ? "No flags in graded behaviours." : "Insufficient evidence to rank risks."}</li>}
        {excluded > 0 && <li className="py-2 text-warn">{excluded} {excluded === 1 ? "trial" : "trials"} excluded from the rate</li>}
        {demo && <li className="pt-3">
          <p className="text-xs text-fg-muted">Guided example · {incidentDemo.id}</p>
          <Link className="mt-1 block text-signal hover:underline" href={incidentDemo.investigate}>Investigate a duplicate ${incidentDemo.amount} refund →</Link>
        </li>}
      </ul>
    </WorkflowPanel>
    </div>
    <RunHistory runs={runs} demo={demo}/>
    <StatisticalConfidence demo={demo} key={runs[0].id} unit={runs[0].total ? 2*runs[0].spend/runs[0].total : 0}/>
  </>;
}

export function AuditIntelligence({ audits, report, demo = false }: { demo?: boolean; audits: Audit[]; report?: AuditReport | null }) {
  const [audit, select] = useState("");
  const [compare, setCompare] = useState(false);
  const active = audits.some(a => a.id === audit) ? audit : "";
  const runs = report?.runs.filter(r => !active || r.audit === active) ?? [];
  const canSweep = !demo && audits.length > 0;
  const comparing = canSweep && compare;
  const usable = runs.filter(r => r.status !== "DEGRADED");
  const warnings = runs.filter(r => r.status === "DEGRADED");
  return <section className="card min-w-0 space-y-4 p-5 text-[13px]" aria-label="Audit intelligence">
    <header className="flex flex-wrap items-center gap-3">
      <h2 className="mr-auto text-base font-semibold">Audit intelligence</h2>
      {!comparing && audits.length > 1 && !!report?.runs.length && <select aria-label="Filter by audit" value={active} onChange={e => select(e.target.value)}
        className="max-w-full rounded-lg border border-line bg-ink-800 px-2 py-2">
        <option value="">All audits</option>{audits.map(a => <option value={a.id} key={a.id}>{a.name}</option>)}</select>}
      {canSweep && <button className="btn-ghost" onClick={() => setCompare(!compare)}>{compare ? "Measurement overview" : "Compare models"}</button>}
    </header>
    {comparing ? <SweepComparison audits={audits} initial={active || audits[0].id} sweeps={report?.sweeps ?? []} /> :
      !report ? <p role="alert">Audit intelligence couldn’t load. Refresh to try again.</p> :
      <>
        {!demo && !!runs.length && <p className="text-xs text-fg-muted">Latest 100 completed Measure runs across the workspace. Sweeps and fix checks are separate.</p>}
        {!!warnings.length && <Link href={evidenceLink(warnings[0],demo)} className="block text-warn">{warnings.length} degraded runs excluded · Review latest ↗</Link>}
        {!!usable.length || !warnings.length ? <Measurements runs={usable} demo={demo}/> : null}
      </>}
  </section>;
}
