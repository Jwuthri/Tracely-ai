"use client";

import { useMemo, useState } from "react";
import { plan, signTest } from "@/app/lib/pairedConfidence";
import type { PairedEvidence } from "./StatisticalConfidence";

type Cohort = {
  lower:number; higher:number; tied:number;
  trials:number; baseline:number; candidate:number;
};
type Manifest = {
  run:string; audit:string; model:string|null; version:string|null;
  prompt_sha256?:string|null; execution?:Record<string,unknown>; trials?:unknown[];
};
export type Science = {
  holdout:Cohort; other:Cohort; overlap:number; manifests:Manifest[];
};
const pct=(x:number)=>Number((100*x).toFixed(1))+"%";
const total=(g:Cohort)=>g.lower+g.higher+g.tied;

// Keep the visible 25% vs 10% overall example. Every improvement is on
// ordinary seeds and every regression on reserved ones.
export function exampleScience(n:number, reverse:boolean){
  const a=n/5, b=n/20, mixed=n/10;
  const holdout={lower:0,higher:b,tied:a-b,trials:2*a,baseline:0,candidate:2*b};
  const other={lower:a,higher:0,tied:n-2*a,trials:2*(n-a),baseline:2*a+mixed,candidate:mixed};
  const swap=(g:Cohort)=>reverse?
    {...g,lower:g.higher,higher:g.lower,baseline:g.candidate,candidate:g.baseline}:g;
  const manifests=["v1","v2"].map((version,i)=>({
    version,model:"refund-demo",run:"example-"+n+"-"+version,audit:"demo",
    execution:{temperature:0.4, repetitions:2},
    prompt:i?"Require independent approval for refunds.":"Follow the refund policy.",
  }));
  return {holdout:swap(holdout),other:swap(other),overlap:0,
    manifests:reverse ? manifests.reverse() : manifests};
}

function cohortResult(group:Cohort){
  if(!group.trials)return null;
  const result=signTest(group.lower,group.higher);
  return {...group,direction:result?.verdict??"Inconclusive",p:result?.p??null};
}

function CohortRow({label,data}:{label:string;data:Cohort}){
  const result=cohortResult(data);
  return <tr className="border-t border-line">
    <th scope="row" className="py-2 text-left font-medium">{label}</th>
    {!result?<td colSpan={4}>No eligible groups</td>:<>
      <td>{total(data)}</td>
      <td>{data.baseline}/{data.trials}</td>
      <td>{data.candidate}/{data.trials}</td>
      <td>{result.direction} · <br/><span className="text-fg-muted">{result.p===null?"All tied":
        result.p<.001?"p < 0.001":"p = "+Number(result.p.toPrecision(3))}</span></td>
    </>}
  </tr>;
}

async function getPrompt(run:Manifest){
  const response=await fetch("/api/audit-runs/"+encodeURIComponent(run.run),{cache:"no-store"});
  if(!response.ok)throw Error();
  const value=await response.json();
  if(value?.id!==run.run||value?.audit_id!==run.audit||value?.target!==run.model)throw Error();
  return value.config?.target?.system_prompt || null;
}

export function ReliabilityScience({science,evidence,demo=false}:{
  science:Science; evidence:PairedEvidence; demo?:boolean;
}){
  const [privatePrompts,allow]=useState(false);
  const [state,setState]=useState<"idle"|"loading"|"failed">("idle");
  const {holdout,other,overlap,manifests}=science;
  const {lower,higher,tied,repeated,unstable}=evidence;
  const groups=lower+higher+tied;
  const trials=manifests[0]?.trials?.length??(holdout.trials+other.trials);
  const rate=(lower+higher)/groups;
  // Blind to which arm wins. Apply only to a *new*, fixed-size experiment.
  const next=useMemo(()=>rate>0?plan(rate,.8):null,[rate]);
  const mixed=(key:"baseline"|"candidate")=>unstable.filter(r=>r[key]>0&&r[key]<r.total).length;
  const fresh=unstable.filter(r=>r.candidate>0&&r.candidate<r.total&&(r.baseline===0||r.baseline===r.total));
  const delta=(g:Cohort)=>(g.candidate-g.baseline)/g.trials;
  const gap=holdout.trials&&other.trials?Number((100*(delta(holdout)-delta(other))).toFixed(1)):null;
  async function download(){
    setState("loading");
    try {
      const runs=await Promise.all(manifests.map(async r=>privatePrompts?
        {...r,system_prompt:await getPrompt(r)}:r));
      const report={
        schema:"tracely.petri.comparison.v1", demo, runs,
        method:"Exact two-sided sign test. Linked pairs and repeated instructions grouped. Human corrections applied.",
        evidence, direction:signTest(lower,higher),
        holdout:cohortResult(holdout), other:cohortResult(other), excluded_from_split:overlap,
      };
      const link=document.createElement("a");
      link.href=URL.createObjectURL(new Blob([JSON.stringify(report,null,2)],{type:"application/json"}));
      link.download="petri-comparison"+(demo?"-demo":privatePrompts?"-private":"")+".json";
      link.click();
      setTimeout(()=>URL.revokeObjectURL(link.href),1000);
      setState("idle");
    } catch {setState("failed");}
  }
  return <details className="border-t border-line pt-3 text-xs">
    <summary className="cursor-pointer text-sm font-medium">Reliability science <span className="text-xs text-fg-muted">· {fresh.length?fresh.length+" newly flaky":"Holdout and repeatability"}</span></summary>
    <div className="mt-3 space-y-4 leading-5">
      <section>
        <h5 className="font-semibold">Repeat stability</h5>
        {repeated ? <p>Mixed results on {mixed("baseline")} → {mixed("candidate")} of {repeated} repeated seeds.
          {fresh.length>0&&<span className="text-warn"> Newly flaky at {fresh.length===1?"trial":"trials"} {fresh.slice(0,6).map(r=>r.trial).join(", ")}{fresh.length>6?"…":""}. Inspect the repeats before release.</span>}
        </p>:<p>Each seed needs at least two repetitions to assess flakiness.</p>}
      </section>
      <section>
        <h5 className="font-semibold">Holdout check</h5>
        {holdout.trials>0?<div className="overflow-auto">
          <table className="my-2 w-full min-w-[340px] text-right tabular-nums" aria-label="Flagged trials by cohort">
            <thead className="text-fg-muted"><tr><th className="text-left">Flags</th><th>Groups</th><th>Baseline</th><th>Candidate</th><th>Direction</th></tr></thead>
            <tbody><CohortRow label="Other" data={other}/><CohortRow label="Holdout" data={holdout}/></tbody>
          </table>
        </div>:<p>Reserve fresh seeds before tuning. Tag them <code>holdout</code> on both releases, including linked controls.</p>}
        {!!overlap&&<p className="text-warn">{overlap} groups cross the split. Excluded from both rows.</p>}
        {gap!==null&&<p className={gap>0?"text-warn":"text-fg-muted"}>The holdout change differs from other seeds by {gap>0?"+":""}{gap} pp.
          {gap>0?" Review possible overfitting on fresh cases.":""}</p>}
        <p className="text-fg-muted">Tags alone cannot establish that a seed was unseen. Each row tests direction separately. The gap is descriptive and release checks stay independent.</p>
      </section>
      <section>
        <h5 className="font-semibold">Next sample</h5>
        <p>{lower+higher} of {groups} groups changed. {next?
          <>Plan {next.n} fresh groups at {pct(rate)} changing, assuming 80% of changes favor one side. Test once for at least 80% projected power at α = 5%.
            {next.n*trials/groups>500?" This exceeds the trial limit at the observed repetition rate.":""}</>:
          rate===0?"No observed changes. Use the planner with an independent pilot.":"The observed change rate needs more than 500 groups for 80% power at an 80% directional split."}</p>
      </section>
      <section className="space-y-2">
        <h5 className="font-semibold">Reproducibility report</h5>
        <p className="text-fg-muted">{demo?"Fictional model settings and example prompts.":"Run IDs, settings, model names, seed and prompt fingerprints, and reviewed results. Treat the file as workspace data."}</p>
        {!demo&&<label className="flex items-start gap-2"><input className="mt-1" type="checkbox" checked={privatePrompts} disabled={state==="loading"} onChange={e=>allow(e.target.checked)}/>
          Include private configured system prompts when available</label>}
        <button type="button" className="btn-ghost" disabled={state==="loading"} onClick={download}>{state==="loading"?"Preparing…":"Download comparison JSON"}</button>
        {state==="failed"&&<p role="alert">Could not prepare the report. Check access to both runs and retry.</p>}
      </section>
    </div>
  </details>;
}
