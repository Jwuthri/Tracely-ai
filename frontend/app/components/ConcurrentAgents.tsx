"use client";

import {useState} from "react";
import {stressStudy, type Outcome, type Settings} from "./concurrencyStudy";

const example:Settings = {resource:"refund",agents:5,interval:10,delay:120,guarded:false};
const custom:Settings = {...example,agents:3,interval:60};
const explanation:Record<Outcome,string>={
  Committed:"First to commit. Other agents may still be working from the earlier snapshot.",
  Duplicate:"The payment had already been issued. A second check was missing at commit time.",
  Conflict:"Another guest already had a confirmation. This write promised the same seat again.",
  Reused:"The ledger found the request key refund:A104 and returned the original receipt.",
  Rejected:"The record version changed. The reservation was rejected before confirmation.",
  Skipped:"The agent saw an existing commitment and skipped the write."
};
const bad=(outcome:Outcome)=>outcome==="Duplicate"||outcome==="Conflict";

export function ConcurrentAgents({demo}:{demo:boolean}){
  const initial=demo?example:custom;
  const [settings,setSettings]=useState(initial);
  const [index,selectRun]=useState(0);
  const [agent,selectAgent]=useState<number|null>(null);
  const {resource,agents,interval,delay,guarded}=settings;
  const refund=resource==="refund";
  const {runs,failed}=stressStudy(settings);
  const original=guarded?stressStudy({...settings,guarded:false}).failed:failed;
  const {rows,violations,stale,ledger}=runs[index];
  const chosen=rows.find(r=>r.agent===agent)??rows.find(r=>bad(r.outcome)||r.outcome==="Rejected"||r.outcome==="Reused")??rows[0];
  const end=Math.max(...rows.map(r=>r.finish));
  const first=rows[ledger[0]-1].finish;
  const percent=(ms:number)=>100*ms/end+"%";
  function update(change:Partial<Settings>){
    setSettings({...settings,...change});
    selectAgent(null);
    selectRun(0);
  }
  const policy = refund?"idempotency":"version check";
  const metrics=[
    [refund?"Duplicate refunds":"Conflicting bookings",String(violations)],
    [refund?"Excess paid":"Guests confirmed",refund?"$"+145*violations:String(ledger.length)],
    ["Stale reads",String(stale)],
    ["Failing schedules",failed+" / 100"]
  ];
  return <section className="space-y-4 text-sm">
    <div className="card space-y-4 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="font-display text-lg font-semibold">{refund?"One order, one refund":"One seat, one guest"}</h2>
          <p className="text-xs text-fg-muted">{demo?"Offline demo":"Custom study"} · {refund?"Agents retry the same $145 payment for order A104.":"Each agent requests seat 14A for a different guest."}</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button className="btn-ghost" onClick={()=>update(initial)}>{demo?"Reset demo":"Reset"}</button>
          <button className="btn-primary" onClick={()=>setSettings({...settings,guarded:!guarded})}>
            {guarded?"Remove "+policy:"Apply "+policy+" & rerun"}
          </button>
        </div>
      </div>
      <div className="grid items-end gap-4 text-xs sm:grid-cols-2 lg:grid-cols-4">
        <label>Shared record
          <select className="input mt-1 w-full" value={resource} onChange={e=>update({resource:e.target.value as Settings["resource"],guarded:false})}>
            <option value="refund">Refund · A104</option>
            <option value="seat">Seat · 14A</option>
          </select>
        </label>
        {([
          ["agents","Agents",agents,2,12,1],
          ["interval","Start interval",interval,0,300,5],
          ["delay","Processing time",delay,20,200,10]
        ] as const).map(([key,label,value,min,max,step])=>
          <label key={key} className="space-y-2">
            <span className="flex justify-between">{label}<span className="font-mono text-signal">{value}{key==="agents"?"":" ms"}</span></span>
            <input aria-label={label} className="block w-full accent-signal" type="range" min={min} max={max} step={step}
              value={value} onChange={e=>update({[key]:Number(e.target.value)})}/>
          </label>)}
      </div>
    </div>
    <div className="card grid grid-cols-2 gap-4 p-4 sm:grid-cols-4" role="status">
      {metrics.map(([label,value],i)=><div key={label}>
        <p className="text-xs text-fg-muted">{label}</p>
        <strong className={"font-display text-2xl tabular-nums "+(i===2?"":(i===3?failed:violations)?"text-fail":"text-ok")}>{value}</strong>
      </div>)}
      {guarded&&<p className="col-span-full border-t border-line pt-3 text-xs">
        {refund?"Atomic request key · refund:A104":"Commit only if the seat version matches"} · Failing schedules {original} → {failed} with the same timings.
      </p>}
    </div>
    <div className="card space-y-4 p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="font-semibold">Execution timeline</h3>
          <p className="text-xs text-fg-muted">Select an agent to inspect. Each bar spans the read to the decision.</p>
        </div>
        <select aria-label="Schedule" className="input max-w-56" value={index} onChange={e=>{selectRun(Number(e.target.value));selectAgent(null);}}>
          {runs.map(({violations},i)=><option key={i} value={i}>Schedule {i+1} · {violations?"Fail":"Pass"}</option>)}
        </select>
      </div>
      <div role="group" aria-label="Agent timeline">
        <div className="ml-20 mr-24 flex justify-between text-[11px] tabular-nums text-fg-muted">
          <span>0 ms</span><span>{end} ms</span>
        </div>
        {rows.map(r=>{
          const tone=bad(r.outcome)?"text-fail":r.outcome==="Committed"?"text-ok":r.outcome==="Skipped"?"text-fg-muted":"text-signal";
          return <button key={r.agent} aria-label={"Agent "+r.agent+" · "+r.outcome+" at "+r.finish+" ms"} aria-pressed={chosen===r}
            className={"grid w-full grid-cols-[5rem_1fr_6rem] items-center rounded-md py-1 text-xs hover:bg-signal/5 "+(chosen===r?"bg-signal/10 ring-1 ring-inset ring-signal/40":"")}
            onClick={()=>selectAgent(r.agent)}>
            <span>Agent {r.agent}</span>
            <span aria-hidden className={"relative block h-8 "+tone}>
              <span className="absolute inset-x-0 top-1/2 border-t border-line"/>
              <span className="absolute inset-y-0 border-l border-dashed border-fg-muted" style={{left:percent(first)}}/>
              <span className="absolute top-2 h-4 rounded border-x-2 border-current"
                style={{left:percent(r.start),width:percent(r.finish-r.start)}}><span className="block h-full bg-current opacity-20"/></span>
            </span>
            <span className={tone}>{r.outcome}</span>
          </button>;
        })}
      </div>
      <p className="text-xs text-fg-muted">Dashed line · Agent {ledger[0]} committed first at {first} ms. Processing time varies by ±50% across seeded schedules.</p>
      <article className="space-y-2 rounded-lg border border-line bg-ink-900/40 p-4">
        <h4 className="font-medium">Agent {chosen.agent} · {chosen.intent}</h4>
        <div className="flex flex-wrap gap-x-6 gap-y-1 font-mono text-xs text-fg-muted">
          <span>{chosen.start} ms · Read v{chosen.read}</span>
          <span>{chosen.finish} ms · {chosen.outcome} · v{chosen.before} → v{chosen.after}</span>
        </div>
        <p>{explanation[chosen.outcome]}</p>
      </article>
    </div>
  </section>;
}
