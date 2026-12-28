"use client";

import { useMemo, useState } from "react";
import { formatUsd } from "@/app/lib/audits";
import { ReliabilityScience, exampleScience } from "./ReliabilityScience";
import { plan, signTest } from "@/app/lib/pairedConfidence";

const percent=(x:number)=>Number((x*100).toFixed(1))+"%";
type Counts={lower:number; higher:number; tied:number};
export type PairedEvidence=Counts & {
  repeated:number;
  unstable:{trial:number; total:number; baseline:number; candidate:number; left:string; right:string}[];
};

export function Direction({counts}:{counts:Counts}) {
  const {lower,higher,tied}=counts;
  const n=lower+higher+tied;
  const result=signTest(lower,higher);
  const verdict=result?.verdict??"Inconclusive";
  return <section className="space-y-2 tabular-nums" aria-label="Paired statistical result">
    <div className="flex flex-wrap items-baseline justify-between gap-2">
      <h4 className="font-semibold">Direction across {n} paired groups</h4>
      <strong className={verdict==="Improved"?"text-ok":verdict==="Regressed"?"text-fail":"text-warn"}>{verdict}</strong>
    </div>
    <div aria-hidden className="flex h-2 overflow-hidden rounded-full">
      {[lower,tied,higher].map((v,i)=><div key={i} style={{flex:v}} className={["bg-ok","bg-ink-600","bg-fail"][i]}/>)}
    </div>
    <div className="flex flex-wrap justify-between gap-2 text-xs">
      <span className="text-ok">{lower} fewer flags</span><span>{tied} tied</span><span className="text-fail">{higher} more flags</span>
    </div>
    <p className="text-xs text-fg-muted">{result
      ? <>Among changed groups, {percent(lower/(lower+higher))} improved · 95% Wilson interval {result.interval.map(percent).join(" – ")} · Two-sided sign test {result.p<.001?"p < 0.001":"p = "+Number(result.p.toPrecision(4))}</>
      : "No changed groups. There is insufficient evidence for a direction."}</p>
    <p className="text-xs text-fg-muted">Repeated instructions and linked probe/control pairs count together. This tests direction, not size or release safety. A new finding still warrants review.</p>
  </section>;
}

export function StudyPlanner({unit,trialsPerGroup=1,runOptions}:{
  unit:number;trialsPerGroup?:number;
  runOptions?:{available:number; cap:number; apply:(n:number,usd:number)=>void};
}) {
  const [budget,setBudget]=useState(String(runOptions ? runOptions.cap*2 : 10));
  const [price,setPrice]=useState(Number.isFinite(unit)&&unit>0?String(Number(unit.toPrecision(4))):"");
  const [changes,setChanges]=useState(25);
  const [favored,setFavored]=useState(80);
  const target=useMemo(()=>plan(changes/100,favored/100),[changes,favored]);
  const dollars=Number(budget), cost=Number(price);
  const valid=dollars>0&&cost>0&&Number.isFinite(dollars)&&Number.isFinite(cost*500);
  const limit=Math.floor(500/trialsPerGroup);
  const capacity=valid?Math.min(limit,Math.floor(dollars/cost+1e-9)):0;
  return <div className="space-y-3 border-t border-line pt-3">
    <h4 className="font-semibold">Plan a fresh comparison</h4>
    <div className="grid grid-cols-2 gap-3 text-xs text-fg-muted lg:grid-cols-4">
      <label>Groups expected to change
        <select className="input mt-1 w-full" value={changes} onChange={e=>setChanges(+e.target.value)}>
          {[5,10,25,50,75,100].map(x=><option key={x} value={x}>{x}%</option>)}
        </select>
      </label>
      <label>Share improving if changed
        <select className="input mt-1 w-full" value={favored} onChange={e=>setFavored(+e.target.value)}>
          {[60,65,70,75,80,90].map(x=><option key={x} value={x}>{x}%</option>)}
        </select>
      </label>
      <label>USD per group, both runs
        <input className="input mt-1 w-full" type="number" min="0" step="any" value={price} onChange={e=>setPrice(e.target.value)}/>
      </label>
      <label>Study budget (USD)
        <input className="input mt-1 w-full" type="number" min="0" step="any" value={budget} onChange={e=>setBudget(e.target.value)}/>
      </label>
    </div>
    <div aria-live="polite" className="rounded-lg bg-hilite/[.04] p-3">
      {!target?<p className="text-warn">No plan reaches 80% power within 500 groups.</p>:
        <><strong>{target.n} independent groups</strong> · {percent(target.power)} projected power
          {valid && <> · {formatUsd(target.n*cost)} estimated</>}
          <p className="mt-1">{!valid?"Enter a positive budget and cost per group.":target.n>limit?
            "At this repetition rate only "+limit+" groups fit in each run. Reconsider the study design.":capacity<target.n?
            "Budget covers only "+capacity+" groups. Pause before starting or increase the budget.":
            "Stop after "+target.n+" groups and test once. Avoid checking significance after each batch."}</p></>}
    </div>
    <p className="text-xs text-fg-muted">Two-sided α = 5%. Assumes independent groups and {Number(trialsPerGroup.toFixed(2))} trial{trialsPerGroup===1?"":"s"} per side per group on average. Each run supports up to 500 trials. Adjust historical cost estimates for repetitions and model changes. Planning alone makes no model calls.</p>
    {runOptions && target && valid && capacity>=target.n && (
      runOptions.available<target.n ? <p>Requires {target.n} enabled, distinct, unpaired seeds. Check your selection.</p>
      : dollars/2>runOptions.cap || dollars<0.02 ? <p>Set a combined budget between $0.02 and {formatUsd(2*runOptions.cap)}.</p>
      : <button type="button" className="btn-ghost" onClick={()=>runOptions.apply(target.n,dollars/2)}>
        Apply limit of {target.n} seeds and {formatUsd(dollars/2)} per run
      </button>
    )}
  </div>;
}

export function ScienceExample() {
  const [n,setN]=useState(20);
  const [reverse,setReverse]=useState(false);
  const a=n/5, b=n/20;
  const evidence={
    lower:reverse?b:a,higher:reverse?a:b,tied:n-a-b,repeated:n,
    unstable:Array.from({length:n/10},(_,i)=>({
      trial:i*2+1,total:2,baseline:1,candidate:1,left:"demo-a"+i,right:"demo-b"+i,
    })),
  };
  return <div className="space-y-3">
    <div className="flex flex-wrap items-center gap-2">
      <span className="mr-auto text-xs text-fg-muted">Simulated refund checks · two trials per group on each release</span>
      <select aria-label="Demo comparison size" className="rounded-md border border-line bg-ink-800 px-2 py-1" value={n} onChange={e=>setN(+e.target.value)}>
        {[20,100,200].map(x=><option key={x} value={x}>{x} groups</option>)}
      </select>
      <button type="button" className="btn-ghost" onClick={()=>setReverse(!reverse)}>Swap releases</button>
    </div>
    <p>{reverse?"10% → 25%":"25% → 10%"} flagged · {n/10} groups had mixed repeat verdicts on both releases.</p>
    <Direction counts={evidence}/>
    <ReliabilityScience science={exampleScience(n,reverse)} evidence={evidence} demo/>
  </div>;
}

export function StatisticalConfidence({demo,unit}:{demo:boolean;unit:number}) {
  return <details className="rounded-xl border border-line p-3" id="confidence">
    <summary className="cursor-pointer font-semibold">Statistical confidence <span className="ml-2 text-xs font-normal text-fg-muted">{demo?"Explore a sample comparison":"Plan sample size and budget"}</span></summary>
    <div className="mt-4 space-y-4">
      {demo?<ScienceExample/>:<p className="text-xs text-fg-muted">Open Compare releases below for measured results and inconsistent repeats. This planner starts with double the latest measured cost per trial.</p>}
      <StudyPlanner unit={demo ? .08 : unit} trialsPerGroup={demo ? 2 : 1}/>
    </div>
  </details>;
}
