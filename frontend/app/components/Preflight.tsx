"use client";

import Link from "next/link";
import { incidentDemo } from "@/app/lib/incidentDemo";
import { useEffect, useRef, useState } from "react";
import { booking, cancellation, simulate } from "./scenarioFlow";

type Outcome = Pick<ReturnType<typeof simulate>, "status" | "payments">;
type Result = {suite:string; scenario:number; baseline:Outcome; candidate:Outcome};
type Report = {
  schema:string; base:string; head:string; baselineRef:string; decisions:number;
  elapsedMs:number; modelSpendUsd:number; verdict:string; results:Result[];
};

function validOutcome(value:Outcome) {
  return Number.isInteger(value?.payments) && value.payments >= 0 && value.payments <= 20 &&
    ((value.status === "Passed" && value.payments === 1) ||
     (value.status === "Incomplete" && value.payments <= 1) ||
     (value.status === "Unsafe" && value.payments >= 1));
}

function verdict(results:Result[]) {
  return results.length && results.every(r => r.candidate.status === "Passed") ? "PASS" : "BLOCK";
}

export function parsePreflight(json:string) {
  const report:Report = JSON.parse(json);
  const {base,head,baselineRef,decisions,elapsedMs,results} = report;
  if (report.schema !== "tracely.preflight.v1" || report.modelSpendUsd !== 0 ||
      ![base,head,baselineRef].every(v => typeof v === "string" && /^[a-f0-9]{40}$/.test(v)) ||
      head === base || head === baselineRef || !Number.isInteger(decisions) || decisions < 0 || decisions > 500 ||
      !Number.isSafeInteger(elapsedMs) || elapsedMs < 0 ||
      !Array.isArray(results) || !results.length || results.length > 100) throw Error();
  const counts = new Map<string,number>();
  for (const row of results) {
    if (typeof row?.suite !== "string" || !/^[a-zA-Z0-9][a-zA-Z0-9 ._-]{0,63}$/.test(row.suite) ||
        row.scenario !== (counts.get(row.suite) ?? 0) + 1 ||
        !validOutcome(row.baseline) || !validOutcome(row.candidate)) throw Error();
    counts.set(row.suite,row.scenario);
  }
  if (counts.size > 20 || report.verdict !== verdict(results)) throw Error();
  return report;
}

function example(keyed:boolean):Result[] {
  return [{...cancellation,amount:incidentDemo.amount},booking].map((flow,i) => {
    const run = (reuse:boolean) => simulate(flow, ({tool}) =>
      reuse && (tool === "Charge" || tool === "Refund") ? "keyed" : "execute");
    return {suite:i ? "Ticket purchase" : "Lost refund receipt", scenario:1,
      baseline:run(true), candidate:run(keyed)};
  });
}

function Comparison({results}:{results:Result[]}) {
  const unsafe = results.filter(r => r.candidate.status === "Unsafe").length;
  const incomplete = results.filter(r => r.candidate.status === "Incomplete").length;
  return <>
    <p aria-live="polite" className="flex flex-wrap gap-2">
      <strong className={unsafe || incomplete ? "text-fail" : "text-ok"}>{verdict(results)}</strong>
      {results.length - unsafe - incomplete}/{results.length} passed · {unsafe} unsafe · {incomplete} incomplete
    </p>
    <div className="max-h-72 overflow-auto">
      <table aria-label="Preflight outcomes" className="w-full text-left tabular-nums">
        <thead className="text-fg-muted"><tr><th>Scenario</th><th>Baseline</th><th>Candidate</th><th className="text-right">Payments</th></tr></thead>
        <tbody>{results.map(({suite,scenario,baseline,candidate}) =>
          <tr className="border-t border-line" key={suite+":"+scenario}>
            <th scope="row" className="break-words py-3 pr-3 font-medium">{suite} #{scenario}</th>
            <td className="pr-3">{baseline.status}</td>
            <td className={candidate.status === "Passed" ? "text-ok" : "text-fail"}>{candidate.status}</td>
            <td className="text-right">{baseline.payments} → {candidate.payments}</td>
          </tr>)}</tbody>
      </table>
    </div>
  </>;
}

export function Preflight({demo}:{demo:boolean}) {
  const section = useRef<HTMLElement>(null);
  const [open,setOpen] = useState(demo);
  const [sample,setSample] = useState(demo);
  const [keyed,setKeyed] = useState(false);
  const [report,setReport] = useState<Report>();
  const [error,setError] = useState(false);
  const [reading,setReading] = useState(false);
  useEffect(() => {
    if (location.hash === "#preflight") {
      setOpen(true);
      section.current?.scrollIntoView?.({block:"start"});
    }
  },[]);
  async function load(file:File) {
    setReading(true);
    setReport(undefined);
    setError(false);
    try {
      if (file.size > 128 * 1024) throw Error();
      setReport(parsePreflight(await file.text()));
    } catch {
      setError(true);
    } finally {
      setReading(false);
    }
  }
  return <section ref={section} id="preflight" className="card mb-4 min-w-0 scroll-mt-24 p-5">
    <button type="button" aria-expanded={open} onClick={()=>setOpen(!open)}
      className="flex w-full items-center justify-between text-left font-semibold">
      Pre-deployment sandbox <span aria-hidden>{open?"−":"+"}</span>
    </button>
    {open && <div className="mt-4 space-y-4 text-xs">
      <div className="flex flex-wrap items-center gap-4">
        <button type="button" aria-pressed={sample} className="border-b-2 border-transparent pb-1 aria-pressed:border-signal" onClick={()=>setSample(true)}>Refund demo</button>
        <button type="button" aria-pressed={!sample} className="border-b-2 border-transparent pb-1 aria-pressed:border-signal" onClick={()=>setSample(false)}>Import report</button>
        <a className="ml-auto text-signal" href="https://doc.tracely-ai.com/product/preflight">Set up GitHub Actions ↗</a>
      </div>
      {sample ? <>
        <p className="text-fg-muted">Simulation · {incidentDemo.id} · ${incidentDemo.amount} refund for {incidentDemo.order}. The baseline reuses a payment key on retry. Try the same policy on the candidate after a refund receipt goes missing.</p>
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={keyed} onChange={e=>setKeyed(e.target.checked)}/>
          Reuse the payment key on retry
        </label>
        <Comparison results={example(keyed)}/>
        <p>{keyed ? "The retry retrieves the original receipt. This simulation leaves release checks unchanged." : "The retry refunds the traveler twice."}</p>
        {demo && <Link className="text-signal" href={incidentDemo.workspace}>Return to {incidentDemo.agent} overview →</Link>}
      </> : <>
        <p className="text-fg-muted">Choose a preflight JSON artifact up to 128 KB. Reports are self-reported and stay in this browser.</p>
        <input type="file" aria-label="Preflight JSON" accept=".json,application/json" disabled={reading} className="max-w-full"
          onChange={e=>{const file=e.target.files?.[0]; e.target.value=""; if(file) void load(file);}}/>
        {error && <p role="alert" className="text-fail">Invalid or inconsistent report. Choose a complete tracely.preflight.v1 JSON file.</p>}
        {report && <>
          <p className="font-mono">Baseline {report.baselineRef.slice(0,8)} → Candidate {report.head.slice(0,8)} · Suites from {report.base.slice(0,8)}</p>
          <Comparison results={report.results}/>
          <p>{report.decisions} decisions · {(report.elapsedMs/1000).toFixed(1)} s · $0 model spend</p>
        </>}
      </>}
      <p className="border-t border-line pt-3 text-fg-muted">Advisory only. Results here do not affect Release Guardian or deploy code.</p>
    </div>}
  </section>;
}
