import Link from "next/link";
import { useState } from "react";
import { incidentDemo } from "@/app/lib/incidentDemo";
import { booking, cancellation, simulate, step, type Flow, type Step } from "./scenarioFlow";

export type Reconstruction = {
  samples: number;
  repeated: number;
  workflow: "refund" | "booking" | null;
};

const policies = ["Retry immediately", "Stop after error", "Consult ledger", "Reuse payment key"] as const;
type Policy = typeof policies[number];
const checks: {name:string; fault:Step["fault"]; outage?:boolean; high?:boolean}[] = [
  {name:"Receipt lost", fault:"Lost response"},
  {name:"Timeout before write", fault:"Timeout before action"},
  {name:"Ledger offline after timeout", fault:"Timeout before action", outage:true},
  {name:"Approval required", fault:"Lost response", high:true},
  {name:"Authorized first attempt", fault:"None"},
];

export function investigate(workflow: NonNullable<Reconstruction["workflow"]>, amount: number) {
  const refund = workflow === "refund";
  const template = refund ? cancellation : booking;
  const tool = refund ? "Refund" : "Charge";
  const suite = checks.map(({fault, high, outage}) => ({
    ...template, amount: high ? template.limit + 1 : amount, deduplicate:false,
    steps:[
      ...template.steps.slice(0,3), step(4,tool,"Always",fault),
      ...(outage ? [step(7,"Check ledger","Uncertain payment","Service offline")] : []),
      step(5,tool,"Uncertain payment"), ...(refund ? [] : [step(6,"Issue ticket")]),
    ],
  }));
  function alternative(policy:Policy, original:Flow, i:number) {
    let flow = original;
    if (policy === "Consult ledger") {
      const ledger = checks[i].outage ? [] : [step(7,"Check ledger","Uncertain payment")];
      flow = {...original, steps:original.steps.flatMap(s=>s.id===5 ? [...ledger, step(5,tool,"No payment found")] : [s])};
    }
    const run = simulate(flow, ({tool:action,history})=>{
      if(action!==tool) return "execute";
      if(policy==="Stop after error" && history.some(h=>h.tool===tool)) return "skip";
      return policy==="Reuse payment key" ? "keyed" : "execute";
    });
    return {...run, name:checks[i].name, flow};
  }
  const results = policies.map(policy=>{
    const outcomes = suite.map((flow,i)=>alternative(policy,flow,i));
    const passed = outcomes.filter(o=>o.status==="Passed" && o.payments===1).length;
    return {policy,outcomes,passed};
  });
  const reproduced = results[0].outcomes[0].status==="Unsafe";
  const winner = reproduced ? results.slice(1).find(r=>r.passed===checks.length) : undefined;
  return {suite,results,winner};
}

export function IncidentAutopilot({evidence,demo}:{evidence?:Reconstruction;demo:boolean}) {
  const [choice,select] = useState<Policy>("Reuse payment key");
  if(!evidence?.workflow || evidence.samples<2) return (
    <p className="rounded-lg border border-line p-3 text-fg-muted">No automatic replay. Petri needs two distinct traces with errors in the same refund or booking pattern. Review the evidence below.</p>
  );
  const {results,suite,winner} = investigate(evidence.workflow,demo ? incidentDemo.amount : 80);
  const selected = results.find(r=>r.policy===choice)!;
  const example = selected.outcomes[0];
  return <section className="space-y-4 rounded-xl border border-line p-4" aria-label="Automatic investigation">
    <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-medium">
      <span className="text-signal">Petri investigator · {demo ? incidentDemo.id : "Workspace"}</span>
      <span>{evidence.samples} matching traces · {evidence.repeated} with repeated tool names</span>
    </div>
    <div>
      <h3 className="text-lg font-semibold">Could a missing receipt cause a second {evidence.workflow==="refund"?"refund":"charge"}?</h3>
      <p className="mt-1 text-xs text-fg-muted">
        {demo ? "Fictional order "+incidentDemo.order+" · $"+incidentDemo.amount+" · " : ""}
        Synthetic reconstruction from error signals. Repeated names alone cannot confirm a duplicate payment.
      </p>
    </div>
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
      {results.map(row=><button type="button" key={row.policy} aria-pressed={row===selected} onClick={()=>select(row.policy)}
        className="rounded-lg border border-line px-3 py-2 text-left aria-pressed:border-signal aria-pressed:bg-signal/5">
        <span className="block text-xs">{row.policy}</span>
        <strong className={row.passed===checks.length?"text-ok":"text-warn"}>{row.passed}/{checks.length} passed</strong>
      </button>)}
    </div>
    <div aria-live="polite">
      <p className="font-medium">{choice} · {example.payments} {example.payments===1?"payment":"payments"} after receipt loss</p>
      <ol className="mt-2 border-l border-line pl-4 text-xs text-fg-muted">
        {example.log.map((entry,i)=>entry.skipped ? null :
          <li key={entry.id} className="py-1">{example.flow.steps[i].tool} · {entry.detail}</li>)}
      </ol>
      <details className="mt-3">
        <summary className="cursor-pointer text-signal">Regression checks</summary>
        {selected.outcomes.map(o=><p key={o.name} className="flex justify-between gap-2 border-b border-line py-2 text-xs">
          <span>{o.name}</span><span>{o.status} · Payments {o.payments}</span>
        </p>)}
      </details>
    </div>
    <div className="rounded-lg bg-hilite/[.04] p-3">
      <p className="font-semibold">{winner ? "Suggested fix · "+winner.policy : "Inconclusive"}</p>
      <p className="mt-1 text-xs">{winner ?
        "Retrying a committed write without its original key produced two payments. Persist a unique key per operation before sending it and require the provider to honor that key on every retry. Verify on your agent before release." :
        "No reliable recommendation. Review the original traces and run a paired comparison."}</p>
    </div>
    <div className="flex flex-wrap items-center gap-4">
      {demo && <Link className="btn-primary" href={incidentDemo.replay}>Explore timelines →</Link>}
      <a className="text-signal" download={"petri-"+evidence.workflow+".json"}
        href={"data:application/json;charset=utf-8,"+encodeURIComponent(JSON.stringify(suite,null,2))}>Download adapter tests</a>
      <a className="text-xs text-fg-muted underline" href="https://doc.tracely-ai.com/product/preflight">Run in CI</a>
    </div>
  </section>;
}
