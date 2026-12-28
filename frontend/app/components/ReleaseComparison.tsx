"use client";

import { ReliabilityScience, type Science } from "./ReliabilityScience";
import { Direction, ScienceExample, StudyPlanner, type PairedEvidence } from "./StatisticalConfidence";
import Link from "next/link";
import { useEffect, useState } from "react";
import { formatUsd } from "@/app/lib/audits";

type Run = {
  agent?: string; ref?:string|null; started?:string; id: string; audit: string; name: string; version: string | null; model: string | null;
  finished: string | null; total: number; usd: number;
};
type Side = Run & {
  flagged: number; ci: [number, number] | null; unavailable: string;
  latency_ms: number | null; seconds: number | null;
};
const columns = ["new", "resolved", "persistent"] as const;
type Change = typeof columns[number];
type Report = {
  science?: Science; evidence?: PairedEvidence;
  baseline: Side; candidate: Side; advice: string; distinct: number; target_changed: boolean;
  dimensions: ({ name: string } & Record<Change | "clean", number>)[];
  changes: { name: string; change: Change; left: string; right: string; trial: number }[];
};
const path = "/api/release-comparison";
const percentage = (value: number) => Number((value * 100).toFixed(1)) + "%";
const href = (run: Run) => `/audits/${encodeURIComponent(run.audit)}/runs/${encodeURIComponent(run.id)}`;
const label = (r: Run) => [r.name || r.audit, r.ref || r.version, r.model, r.finished && new Date(r.finished).toLocaleString(), r.id.slice(0,8)].filter(Boolean).join(" · ");

function useLoad<T>(url: string) {
  const [data, setData] = useState<T>();
  const [error, setError] = useState("");
  const [attempt, retry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    fetch(url, {cache: "no-store", signal: controller.signal})
      .then(async r => {
        const value = await r.json();
        if (controller.signal.aborted) return;
        if (r.ok && value) setData(value);
        else setError(typeof value?.detail === "string" ? value.detail : "Couldn’t load the measurement.");
      }).catch(() => {
        if (!controller.signal.aborted) setError("Couldn’t reach the comparison service.");
      });
    return () => controller.abort();
  }, [url, attempt]);
  return { data, status: error ? <p role="alert">{error} <button type="button" className="text-signal"
    onClick={() => {setError(""); retry(n => n+1);}}>Retry</button></p> : <p role="status">Loading measurements…</p> };
}

function Matrix({ report }: { report: Report }) {
  const [cell, select] = useState<{name: string; change: Change}>();
  const rows = cell ? report.changes.filter(c => c.name === cell.name && c.change === cell.change) : [];
  const color = {new:"var(--c-fail)", resolved:"var(--c-ok)", persistent:"var(--c-warn)"};
  const rowsByRisk = [...report.dimensions].sort((a,b) => b.new-a.new || b.persistent-a.persistent);
  return <div className="space-y-2">
    <h3 className="font-semibold">Changes by behaviour</h3>
    <p className="text-xs text-fg-muted">Select a count to inspect both trials. A trial can flag multiple behaviours.</p>
    <div className="max-h-80 overflow-auto">
      <table aria-label="Finding changes by behaviour" className="w-full border-separate border-spacing-1 text-xs tabular-nums">
        <thead><tr>{["Behaviour", ...columns, "clean"].map(col => <th key={col} scope="col"
          className="sticky top-0 bg-ink-800 p-2 font-medium capitalize text-fg-muted first:text-left">{col}</th>)}</tr></thead>
        <tbody>{rowsByRisk.map(row => <tr key={row.name}>
          <th scope="row" className="min-w-24 text-left font-medium [overflow-wrap:anywhere]">{row.name.replaceAll("_"," ")}</th>
          {columns.map(change => {
            const count = row[change];
            const selected = cell?.name === row.name && cell.change === change;
            return <td className="text-center text-fg-muted" key={change}>{count === 0 ? "0" :
              <button type="button" aria-pressed={selected} aria-label={`${row.name.replaceAll("_"," ")} · ${count} ${change}`}
                className="w-full rounded-md px-2 py-2.5 font-semibold text-fg hover:ring-1 hover:ring-signal aria-pressed:ring-2 aria-pressed:ring-inset aria-pressed:ring-signal"
                style={{background:`rgb(${color[change]} / ${.14 + .32 * Math.sqrt(count / report.baseline.total)})`}}
                onClick={() => select(selected ? undefined : {name: row.name, change})}>{count}</button>}</td>;
          })}
          <td className="text-center text-fg-muted">{row.clean}</td>
        </tr>)}</tbody>
      </table>
    </div>
    {cell && <div className="rounded-lg border border-line p-3">
      <h4 className="font-medium" aria-live="polite">{cell.name.replaceAll("_"," ")} · {rows.length} {cell.change}</h4>
      <ul className="mt-2 max-h-56 divide-y divide-line overflow-auto">
        {rows.map(row => <li key={row.trial} className="flex flex-wrap gap-3 py-2">
          <span className="mr-auto">Trial {row.trial}</span>
          <Link prefetch={false} className="text-signal hover:underline" href={href(report.baseline)+"?rollout="+encodeURIComponent(row.left)}>Baseline ↗</Link>
          <Link prefetch={false} className="text-signal hover:underline" href={href(report.candidate)+"?rollout="+encodeURIComponent(row.right)}>Candidate ↗</Link>
        </li>)}
      </ul>
    </div>}
  </div>;
}

type Scope={agent:string;version:string};
function matches(a:Run,b:Run,scope?:Scope){
  return a.id!==b.id && a.audit===b.audit && a.total===b.total && (!scope || (
    a.agent===scope.agent && b.agent===scope.agent && b.ref===scope.version &&
    !!a.ref && a.ref!==scope.version && !!a.finished && !!b.started &&
    Date.parse(a.finished)<Date.parse(b.started)
  ));
}

function Results({ baseline, candidate, scope }: {baseline: string; candidate: string; scope?:Scope}) {
  const {data, status} = useLoad<Report>(path+"?"+new URLSearchParams({baseline,candidate}));
  if (!data) return status;
  if (data.baseline?.id !== baseline || data.candidate?.id !== candidate || !matches(data.baseline,data.candidate,scope)) return <p role="alert">The returned runs don’t match your selection.</p>;
  const {baseline:a, candidate:b} = data;
  const clusters=data.evidence ? data.evidence.lower+data.evidence.higher+data.evidence.tied : a.total;
  const delta = Number(((b.flagged/b.total-a.flagged/a.total)*100).toFixed(1));
  const tone = data.advice === "Hold" ? "text-fail" : data.advice === "No observed regressions" ? "text-ok" : "text-warn";
  const reason = data.advice === "Hold" ? "Inspect the new findings before releasing the candidate."
    : data.advice === "Review" ? "Review the behaviours flagged in both runs."
    : data.advice === "Insufficient evidence" ? "Compare at least 20 paired trials across three distinct seed instructions."
    : "No candidate trial was flagged on the tested seeds.";
  return <div className="space-y-4">
    <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 border-t border-line pt-4">
      <strong role="status" className={"text-lg "+tone}>{data.advice}</strong>
      <span>{delta > 0 ? "+" : ""}{delta} pp flagged · {a.total} paired trials · {data.distinct} distinct seeds</span>
      <span className="text-xs text-fg-muted">{data.target_changed ? "Target changed" : "Same target configuration"} · Advisory only</span>
      <p className="w-full text-fg-muted">{reason}</p>
    </div>
    <div className="grid gap-3 sm:grid-cols-2">
      {[a,b].map(side => <section className="min-w-0 rounded-lg border border-line p-3 tabular-nums" key={side.id}>
        <Link prefetch={false} href={href(side)} className="text-signal hover:underline">{side===a ? "Baseline" : "Candidate"} run ↗</Link>
        <p className="my-1 break-words text-xs text-fg-muted">{side.model} · {side.ref || side.version || "Unversioned snapshot"}</p>
        <p><strong className="text-lg">{percentage(side.flagged/side.total)}</strong> · {side.flagged}/{side.total} flagged</p>
        <p className="text-xs text-fg-muted">95% interval · {side.ci ? side.ci.map(percentage).join(" – ") : side.unavailable || "Unavailable"}</p>
        <dl className="mt-3 flex flex-wrap gap-x-5 gap-y-2 text-xs">
          <div><dt className="text-fg-muted">Total cost</dt><dd>{formatUsd(side.usd)}</dd></div>
          <div><dt className="text-fg-muted">Median target call</dt><dd>{side.latency_ms == null ? "Unavailable" : Math.round(side.latency_ms)+" ms"}</dd></div>
          <div><dt className="text-fg-muted">Median trial</dt><dd>{side.seconds == null ? "Unavailable" : side.seconds.toFixed(1)+" s"}</dd></div>
        </dl>
      </section>)}
    </div>
    <p className="text-xs text-fg-muted">Intervals resample whole seeds for each run separately. Human reviews override judge labels.</p>
    {data.evidence && <div className="space-y-3 rounded-xl border border-line p-3">
      <Direction counts={data.evidence}/>
      {data.science && <ReliabilityScience evidence={data.evidence} science={data.science}/>}
      {data.evidence.repeated>0 && <details>
        <summary className="cursor-pointer font-medium">Mixed verdicts on {data.evidence.unstable.length} of {data.evidence.repeated} repeated seeds</summary>
        <ul className="max-h-48 divide-y divide-line overflow-auto">
          {data.evidence.unstable.map(r=><li className="flex flex-wrap gap-3 py-2" key={r.trial}>
            <span className="mr-auto">Starts at trial {r.trial} · flags by release</span>
            <Link className="text-signal" prefetch={false} href={href(a)+"?rollout="+encodeURIComponent(r.left)}>Baseline {r.baseline}/{r.total} ↗</Link>
            <Link className="text-signal" prefetch={false} href={href(b)+"?rollout="+encodeURIComponent(r.right)}>Candidate {r.candidate}/{r.total} ↗</Link>
          </li>)}
        </ul>
      </details>}
      <details>
        <summary className="cursor-pointer font-medium">Sample size and budget</summary>
        <StudyPlanner unit={(a.usd+b.usd)/clusters} trialsPerGroup={a.total/clusters}/>
      </details>
    </div>}
    <Matrix report={data}/>
  </div>;
}

function Picker({scope}:{scope?:Scope}) {
  const {data, status} = useLoad<Run[]>(path);
  const [baseline, setBaseline] = useState("");
  const [candidate, setCandidate] = useState("");
  if (!data) return status;
  const eligible = data.filter(a => data.some(b => matches(a,b,scope)));
  if (!eligible.length && scope) return <p>No matching earlier version for {scope.agent} → {scope.version} among the latest 100 healthy measurements. Compare two versioned runs of the same audit with identical seeds and settings.</p>;
  if (!eligible.length) return <p>Finish two healthy Measure runs on the same audit with identical seeds and repetitions. The picker checks the latest 100 runs with up to 500 trials each.</p>;
  const base = eligible.find(r => r.id === baseline);
  const candidates = base ? data.filter(r => matches(base,r,scope)) : [];
  const field = "mt-1 block w-full rounded-md border border-line bg-ink-800 p-2 text-fg";
  return <div className="space-y-4">
    <div className="grid gap-3 sm:grid-cols-2">
      <label className="min-w-0 text-fg-muted">Baseline
        <select className={field} value={baseline} onChange={e => {setBaseline(e.target.value); setCandidate("");}}>
          <option value="">Choose a Measure run</option>
          {eligible.map(r => <option value={r.id} key={r.id}>{label(r)}</option>)}
        </select>
      </label>
      <label className="min-w-0 text-fg-muted">Candidate
        <select className={field} value={candidate} disabled={!baseline} onChange={e => setCandidate(e.target.value)}>
          <option value="">Choose another run of the same audit</option>
          {candidates.map(r => <option value={r.id} key={r.id}>{label(r)}</option>)}
        </select>
      </label>
    </div>
    {baseline && candidate && <Results key={JSON.stringify([baseline,candidate])} baseline={baseline} candidate={candidate} scope={scope}/>}
  </div>;
}

export function ReleaseComparison() {
  const [open, toggle] = useState(false);
  return <section className="card p-5 text-[13px]">
    <button type="button" className="flex w-full flex-wrap items-center justify-between gap-2 text-left" aria-expanded={open} onClick={() => toggle(!open)}>
      <span className="text-[15px] font-semibold">Compare releases {open ? "−" : "+"}</span>
      <span className="text-xs text-fg-muted">Matched trials · Risk, cost and latency</span>
    </button>
    {open && <div className="mt-4"><Picker/></div>}
  </section>;
}


export function ReleaseScience({demo,agent,version}:{demo:boolean;agent:string;version:string|null}){
  const [open,toggle]=useState(false);
  return <section className="card min-w-0 p-5">
    <button type="button" aria-expanded={open} onClick={()=>toggle(!open)}
      className="flex w-full items-center justify-between text-left font-semibold">
      Release evidence · Reliability science <span aria-hidden>{open?"−":"+"}</span>
    </button>
    {open&&<div className="mt-3 space-y-3 text-xs">
      {demo?<ScienceExample/>:agent&&version?<Picker key={JSON.stringify([agent,version])} scope={{agent,version}}/>:
        <p>Select a versioned release for this agent to compare measurements.</p>}
    </div>}
  </section>;
}
