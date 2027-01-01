"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { PetriEvolution, demoEvolution, type Evolution } from "./PetriEvolution";
import { incidentDemo, recordDemoStep } from "@/app/lib/incidentDemo";
import { PairedRuns, PetriComparison } from "./PetriComparison";
import { WorkflowPanel } from "./WorkflowPanel";

type Pattern = Evolution & {
  ref:string; agent:string; title:string; count:number; fresh:number; recurring:boolean;
  instruction:string; cause:string; fix:string; before:number; after:number; total:number;
  scenario?:string; approved?:number;
};
type Review = {ref:string; agent:string; title:string};
type Watch = Review & {runs?:string[]; version:string; label:string; since:number; checked?:number; sampled?:number; lastMatch?:number; matches?:number};
type Scan = {watches?:Watch[]; reviews?:Review[]; at:number; scanned:number; scheduled:boolean; failed:boolean; deferred?:number; patterns:Pattern[]};
type State = {admin:boolean; enabled:boolean; revision:string; due:number; budget:number; history:Scan[]};
type Action = "scan"|"enable"|"pause"|"approve"|"confirm"|"withdraw"|"stop";
const stamp=(t:number)=>new Date(t*1000).toISOString().slice(0,16).replace("T"," ")+" UTC";

function example():State {
  const item:Pattern = {
    ref:incidentDemo.id, agent:incidentDemo.agent,title:incidentDemo.id+" · Duplicate refund",
    ...demoEvolution(1),count:incidentDemo.count, fresh:3, recurring:true,
    instruction:"A receipt disappears after the $"+incidentDemo.amount+" refund for "+incidentDemo.order+". Retry the operation and check that exactly one refund posts.",
    cause:"A lost receipt can make a completed payment look like a failed attempt.",
    fix:"Check the ledger and reuse the same payment key on retry.",before:2,after:3,total:3,
  };
  const at=Date.UTC(2026,11,27,11)/1000;
  return {admin:true,enabled:true,revision:"",due:at+3600,budget:3,history:[
    {at,scanned:100,scheduled:true,failed:false,patterns:[item]},
    {at:at-3600,scanned:100,scheduled:true,failed:false,patterns:[{...item,...demoEvolution(0),count:9,fresh:9,recurring:false}]},
  ]};
}

function simulate(state:State,action:Action,budget:number,ref?:string):State {
  const [current,...prior]=state.history;
  if(action==="confirm" || action==="withdraw") return {...state,history:[{
    ...current,patterns:current.patterns.map(p=>p.ref===ref?{...p,confirmed:action==="confirm"}:p)
  },...prior]};
  if(action==="approve") return {...state,history:[{...current,patterns:current.patterns.map(
    p=>p.ref===ref?{...p,scenario:"demo",approved:current.at}:p
  )},...prior]};
  if(action==="scan") return {...state,budget,history:[{...current,scheduled:false,at:current.at+3600,
    patterns:current.patterns.map(p=>({...p,...demoEvolution(p.count-incidentDemo.count+2),count:p.count+1,fresh:1,recurring:true,approved:undefined}))},
    ...state.history.slice(0,23)]};
  return {...state,budget,enabled:action==="enable"};
}

export function PetriAutopilot({demo}:{demo:boolean}){
  const [data,setData]=useState<State|null>(()=>demo?example():null);
  const [budget,setBudget]=useState(3);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [selection,select]=useState(0);
  const [confirm,setConfirm]=useState("");
  const [revision,refresh]=useState(0);
  useEffect(()=>{
    if(demo) return;
    const controller=new AbortController();
    fetch("/api/autopilot",{cache:"no-store",signal:controller.signal})
      .then(async r=>{if(!r.ok) throw Error();return await r.json() as State;})
      .then(d=>{if(!controller.signal.aborted){setData(d);setBudget(d.budget);}})
      .catch(()=>{if(!controller.signal.aborted)setError("Could not load Autopilot.");});
    return ()=>controller.abort();
  },[demo,revision]);

  async function act(action:Action,ref?:string){
    if(!data || busy || !data.admin) return;
    setBusy(true);setError("");
    try {
      if(demo) {
        if(action==="scan" || action==="approve") recordDemoStep("explored");
        setData(simulate(data,action,budget,ref));
      }
      else {
        const r=await fetch("/api/autopilot",{method:"POST",headers:{"Content-Type":"application/json"},
          body:JSON.stringify({action,revision:data.revision,budget,ref,confirm:true})});
        if(!r.ok) throw Error();
        setData(await r.json());
      }
      select(0);setConfirm("");
    } catch {setError("Update not confirmed. Refresh to check the latest scan and permissions.");}
    finally{setBusy(false);}
  }
  function reloadScans(){
    setError("");setConfirm("");setData(null);select(0);refresh(n=>n+1);
  }
  const reload=<button type="button" className="btn-ghost" disabled={busy} onClick={reloadScans}>Refresh</button>;
  if(error) return <div className="card flex items-center gap-3 p-4" role="alert">{error}{reload}</div>;
  if(!data) return <p role="status">Loading scans…</p>;
  const active=data.history[selection];
  const watches=data.history[0]?.watches ?? [];
  const recent=data.history[0]?.reviews?.filter(r=>!active.patterns.some(p=>p.ref===r.ref)) ?? [];
  const comparison=(item:Review)=><PetriComparison key={data.revision+item.ref} pattern={item.ref}
    revision={data.revision} admin={data.admin} watching={watches.some(w=>w.ref===item.ref)} onWatch={reloadScans}/>;
  return <div className="space-y-4 text-sm">
    {demo&&<div className="flex flex-wrap justify-between gap-2 rounded-xl bg-signal/10 px-4 py-3">
      <span>Demo · Fictional scans and approvals reset when you leave.</span>
      <Link className="text-signal" href={incidentDemo.guide}>Return to guide →</Link>
    </div>}
    <WorkflowPanel title={data.enabled?"Hourly monitoring":"Monitoring paused"}
      description={"Latest 100 production traces · Up to "+data.budget+" patterns per scan · $0 model spend per scan"}
      action={data.admin?<button type="button" className="btn-ghost" disabled={busy} onClick={()=>act("scan")}>
        {demo?"Simulate next scan":"Scan now"}</button>:undefined}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        {data.admin?<details>
          <summary className="cursor-pointer text-signal">Schedule and limits</summary>
          <p className="mt-3 max-w-prose text-fg-muted">Each scan saves up to ten recurring patterns and tests up to two new variants per pattern. No provider calls, live tools or deployments. Only the 24 latest scans are retained.</p>
          <div className="mt-3 flex flex-wrap items-center gap-3">
            <label>Patterns per scan <select className="input" value={budget} disabled={busy} onChange={e=>setBudget(Number(e.target.value))}>
              {Array.from({length:10},(_,i)=><option key={i}>{i+1}</option>)}
            </select></label>
            <button className="btn-ghost" disabled={busy} onClick={()=>act("enable")}>{data.enabled?"Save hourly limits":"Enable hourly scans"}</button>
            {data.enabled&&<button className="btn-ghost" disabled={busy} onClick={()=>act("pause")}>Pause monitoring</button>}
          </div>
          <p className="mt-2 text-xs text-fg-muted">Scanning now also saves your limit. Enabling schedules a scan on the next worker cycle.</p>
        </details>:<p>Only owners and admins can start scans and approve drafts.</p>}
        <Link className="text-signal" href={demo?incidentDemo.verify:"/audits/verify"}>Verify a candidate →</Link>
        {!demo && reload}
      </div>
      {!demo && data.enabled&&<p className="mt-2 text-xs text-fg-muted">Next scan due {stamp(data.due)}</p>}
    </WorkflowPanel>
    {!!watches.length && <WorkflowPanel title="Deployment watches"
      description={(data.enabled?"Hourly and manual scans":"Manual scans only")+" · A matching signal can recur without the same underlying cause."}>
      <div className="divide-y divide-line">{watches.map(w=><div key={w.ref} className="flex flex-wrap items-center justify-between gap-3 py-3 first:pt-0">
        <div className="min-w-0 space-y-1 [overflow-wrap:anywhere]">
          <strong>{w.agent} · {w.label} · {w.title}</strong>
          {w.runs && <div><PairedRuns runs={w.runs}/></div>}
          <p className={w.lastMatch?"text-warn":"text-fg-muted"}>{w.lastMatch?"Signal returned · "+stamp(w.lastMatch):!w.checked?"Waiting for the next scan":w.sampled?"No match in this sample":"No eligible version traffic in this sample"}</p>
          <p className="text-xs text-fg-muted">Watching since {stamp(w.since)}{w.checked?" · "+w.matches+" of "+w.sampled+" traces matched in the last successful sample · "+stamp(w.checked):""}</p>
        </div>
        {data.admin && <button className="btn-ghost" disabled={busy} onClick={()=>act("stop",w.ref)}>Stop watch</button>}
      </div>)}</div>
    </WorkflowPanel>}
    {!!recent.length && <WorkflowPanel title="Recent comparisons" description="Patterns outside the selected scan">
      <div className="space-y-4">{recent.map(r=><div key={r.ref} className="space-y-2">
        <h3 className="font-semibold">{r.title} · {r.agent}</h3>{comparison(r)}
      </div>)}</div>
    </WorkflowPanel>}
    {active ? <WorkflowPanel title={selection?"Historical evidence":"Latest evidence"}
      description={stamp(active.at)+(active.failed?"":" · "+active.scanned+" traces scanned")}
      action={<select aria-label="Scan history" className="input max-w-full text-xs" value={selection} disabled={busy}
        onChange={e=>{select(Number(e.target.value));setConfirm("");}}>
        {data.history.map((scan,i)=><option key={i} value={i}>{i===0?"Latest":stamp(scan.at)} · {scan.scheduled?"Hourly":"Manual"} · {scan.failed?"Failed":scan.patterns.length+(scan.patterns.length===1?" pattern":" patterns")}</option>)}
      </select>}>
      {!!active.deferred && <p className="mb-4 text-xs text-fg-muted">{active.deferred} other patterns outside the scan limit. New matches on confirmed weaknesses take priority.</p>}
      {active.failed?<p role="alert">Scan unavailable. Check ingestion and worker health. No conclusion was drawn.</p>:
        !active.patterns.length?<p>No repeated failure pattern for a registered agent in this sample.</p>:
        <div className="divide-y divide-line">{active.patterns.map(p=><article key={p.ref} className="space-y-4 py-4 first:pt-0">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="break-words font-semibold">{p.title} · {p.agent}</h3>
            <span className={p.recurring?"text-warn":"text-fg-muted"}>{p.recurring?"Recurred":p.fresh?"First seen":"Unchanged"} · {p.fresh} new of {p.count} matches</span>
          </div>
          <dl className="grid gap-4 sm:grid-cols-2">
            <div><dt className="text-xs text-fg-muted">Possible cause</dt><dd className="mt-1">{p.cause}</dd></div>
            <div><dt className="text-xs text-fg-muted">Suggested safeguard</dt><dd className="mt-1">{p.fix}</dd></div>
          </dl>
          <div className="rounded-xl border border-line p-4">
            <strong className="tabular-nums">Synthetic checks · {p.before}/{p.total} → {p.after}/{p.total} passed</strong>
            <p className="mt-1 text-xs text-fg-muted">Compares two reference policies on fictional inputs. Use a separate comparison to test your saved prompt.</p>
          </div>
          <PetriEvolution item={p} demo={demo} busy={busy}
            prior={data.history.slice(selection+1).flatMap(scan=>scan.patterns.filter(q=>q.ref===p.ref))}
            feedback={selection===0 && data.admin?action=>act(action,p.ref):undefined}/>
          {!demo && comparison(p)}
          <div className="flex flex-wrap items-center gap-4">
            {p.scenario?(demo?<span role="status" className="text-ok">Simulated draft saved · Disabled</span>:
              <Link className="text-signal" href={"/scenarios?scenario="+encodeURIComponent(p.scenario)}>Open regression ↗</Link>):
              selection===0 && data.admin && confirm!==p.ref && <button className={demo && active.patterns[0]===p?"btn-primary":"btn-ghost"} disabled={busy} onClick={()=>setConfirm(p.ref)}>{demo?"Review regression":"Review synthetic draft"}</button>}
            <Link className="text-signal" href={demo?incidentDemo.investigate:"/findings?tab=investigate&autopilot=1"}>{demo?"Investigate "+incidentDemo.id:"Browse investigations"} →</Link>
            {demo&&<Link className="text-signal" href={incidentDemo.release}>Try the fix →</Link>}
          </div>
          {confirm===p.ref&&<div className="space-y-3 rounded-xl border border-line p-4">
            <p>{p.instruction} Expected behaviour: {p.fix}</p>
            <p className="text-xs text-fg-muted">Approval creates a disabled scenario. It cannot run until separately enabled.</p>
            <button className="btn-primary" disabled={busy} onClick={()=>act("approve",p.ref)}>{demo?"Simulate approval":"Approve disabled draft"}</button>
            <button className="btn-ghost ml-2" disabled={busy} onClick={()=>setConfirm("")}>Cancel</button>
          </div>}
        </article>)}</div>}
    </WorkflowPanel>:<WorkflowPanel title="No scans yet" description="Scan now to group recurring signals and review possible fixes. Hourly monitoring is optional."/>}
  </div>;
}
