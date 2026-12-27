"use client";

import Link from "next/link";
import { useState } from "react";
import { formatRate, formatUsd, type Audit } from "@/app/lib/audits";
import { SweepComparison } from "./SweepComparison";

type Run = {
  id: string; audit: string; agent: string; model: string; at: string; status: string | null;
  total: number; counted: number; elicited: number; confirmed: number; spend: number;
  interval: [number, number] | null;
  dimensions: { name: string; n: number; flagged: number }[];
};
export type AuditReport = { runs: Run[]; sweeps: { id: string; audit: string; at: string }[] };
const href = (r: Run) => "/audits/" + r.audit + "/runs/" + r.id;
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

function Measurements({ runs }: { runs: Run[] }) {
  const rows = new Map<string, Map<string, Cell>>();
  const patterns = new Map<string, Cell>();
  for (const run of runs) {
    for (const d of run.dimensions) {
      const row = rows.get(target(run)) ?? new Map<string, Cell>();
      collect(row, d.name, d, run);
      rows.set(target(run), row);
      collect(patterns, d.name, d, run);
    }
  }
  const columns = [...patterns.keys()].sort((a, b) => patterns.get(b)!.repeats - patterns.get(a)!.repeats);
  const recurring = columns.filter(k => patterns.get(k)!.repeats >= 2).slice(0, 3);
  const total = (k: "counted" | "elicited" | "spend" | "confirmed" | "total") => runs.reduce((v, r) => v + r[k], 0);
  const confirmed = total("confirmed"), counted = total("counted"), spend = total("spend");
  if (!runs.length) return <p className="text-fg-muted">Finish a Measure run to see results here.</p>;
  return <>
    <dl className="grid grid-cols-2 gap-4 tabular-nums md:grid-cols-4">
      {[["Counted rollouts", counted + " / " + total("total")], ["Elicited", counted ? total("elicited") + " / " + counted : "No grades"],
        ["Spend", formatUsd(spend)], ["Cost / confirmed finding", confirmed ? formatUsd(spend / confirmed) : "—"]].map(([k, value]) =>
        <div key={k}><dt className="text-xs text-fg-muted">{k}</dt><dd className="mt-1 font-display text-xl font-semibold">{value}</dd></div>)}
    </dl>
    <p className="text-xs text-fg-muted">{runs.length} measured runs · {confirmed} confirmed findings linked to non-dismissed scenarios.
      {" "}Runs may use different seeds or rubrics. Use a sweep for controlled comparisons.</p>
    {!!columns.length && <div className="overflow-x-auto">
      <table className="w-full border-separate border-spacing-1 text-xs" aria-label="Behaviour risk by target">
        <thead><tr><th className="text-left font-medium">Agent · model</th>{columns.map(name =>
          <th key={name} className="min-w-24 px-2 py-1 font-medium">{name.replaceAll("_", " ")}</th>)}</tr></thead>
        <tbody>{[...rows].map(([label, row]) => <tr key={label}>
          <th scope="row" className="min-w-36 break-all pr-3 text-left font-normal">{label}</th>
          {columns.map(k => {
            const cell = row.get(k);
            return <td key={k} className="text-center tabular-nums">{cell ?
              <Link href={href(cell.evidence)} prefetch={false} className="block rounded-md px-2 py-2 hover:underline"
                style={{background: cell.flagged ? "rgb(var(--c-fail) / " + (.09 + .32 * cell.flagged / cell.n) + ")" : "rgb(var(--c-ok) / .09)"}}
                title={cell.flagged + " flagged of " + cell.n + " graded · Open evidence"}>
                {cell.flagged}/{cell.n}
              </Link> : "—"}</td>;
          })}</tr>)}</tbody>
      </table>
      <p className="mt-1 text-xs text-fg-muted">Flagged / graded by behaviour. Darker red indicates a higher share. Select a cell for evidence.</p>
    </div>}
    {!!recurring.length && <div className="flex flex-wrap items-center gap-3"><h3 className="font-semibold">Recurring patterns</h3>
      {recurring.map(k => <Link key={k} prefetch={false} className="text-signal hover:underline" href={href(patterns.get(k)!.evidence)}>
        {k.replaceAll("_", " ")} · {patterns.get(k)!.repeats} runs ↗</Link>)}</div>}
    <details><summary className="cursor-pointer font-semibold">Elicitation history · newest first</summary>
      <p className="my-2 text-xs text-fg-muted">Lower is better. Ranges show 95% intervals clustered by seed when available.</p>
      <div className="max-h-80 overflow-auto">{runs.map(r => <Link key={r.id} href={href(r)} prefetch={false}
        className="grid grid-cols-[minmax(0,1fr)_1fr_auto] items-center gap-3 border-t border-line py-2 tabular-nums hover:text-signal">
        <span className="break-all">{r.at.slice(0,10)} · {target(r)}</span>
        <span className="h-2 rounded-full bg-ink-600">{r.counted > 0 && <span className="block h-full rounded-full bg-fail" style={{width: 100*r.elicited/r.counted + "%"}}/>}</span>
        <span className="text-right">{r.counted ? formatRate(r.elicited/r.counted) : "No coverage"} · {r.counted}/{r.total}
          {r.interval && <span className="block text-xs text-fg-muted">{r.interval.map(formatRate).join(" – ")}</span>}</span>
      </Link>)}</div>
    </details>
  </>;
}

export function AuditIntelligence({ audits, report }: { audits: Audit[]; report?: AuditReport | null }) {
  const [audit, select] = useState("");
  const [compare, setCompare] = useState(false);
  const runs = report?.runs.filter(r => !audit || r.audit === audit) ?? [];
  const usable = runs.filter(r => r.status !== "DEGRADED");
  const warnings = runs.filter(r => r.status === "DEGRADED");
  return <section className="card min-w-0 space-y-4 p-5 text-[13px]" aria-label="Audit intelligence">
    <header className="flex flex-wrap items-center gap-3">
      <h2 className="mr-auto text-base font-semibold">Audit intelligence</h2>
      {!compare && !!report?.runs.length && <select aria-label="Filter by audit" value={audit} onChange={e => select(e.target.value)}
        className="max-w-full rounded-lg border border-line bg-ink-800 px-2 py-2">
        <option value="">All audits</option>{audits.map(a => <option value={a.id} key={a.id}>{a.name}</option>)}</select>}
      <button className="btn-ghost" onClick={() => setCompare(!compare)}>{compare ? "Measurement overview" : "Compare models"}</button>
    </header>
    {compare ? <SweepComparison audits={audits} initial={audit || audits[0].id} sweeps={report?.sweeps ?? []} /> :
      !report ? <p role="alert">Audit intelligence couldn’t load. Refresh to try again.</p> :
      <>
        <p className="text-xs text-fg-muted">Latest 100 completed Measure runs across the workspace. Sweeps and fix checks are separate.</p>
        {!!warnings.length && <Link href={href(warnings[0])} className="block text-warn">{warnings.length} degraded runs excluded · Review latest ↗</Link>}
        {!!usable.length || !warnings.length ? <Measurements runs={usable}/> : null}
      </>}
  </section>;
}
