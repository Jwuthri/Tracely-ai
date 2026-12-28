"use client";

import Link from "next/link";
import {useEffect,useState} from "react";
import {TwinCalibrationPanel} from "./TwinCalibrationPanel";
import {demoCalibration,demoComparison,type Calibration,type Comparison,type Load} from "./twinCalibration";
import {campaign,demoProfile,presets,type Profile,type Variant} from "./twinCampaign";

type Twin={agent:string;revision:number;captured:string;profile:Profile[];variants:Variant[];stress:boolean;calibration?:Calibration;comparison?:Comparison|null;load?:Load};
const names=["Baseline","Candidate A","Candidate B"];
const access="Twin unavailable. Check agent selection and owner or admin access.";

function Simulator({initial,demo}:{initial:Twin;demo:boolean}){
  const [saved,setSaved]=useState(initial);
  const [variants,setVariants]=useState(initial.variants);
  const [stress,setStress]=useState(initial.stress);
  const [load,setLoad]=useState<Load>(initial.load??"normal");
  const [active,choose]=useState(1);
  const [trial,pick]=useState(0);
  const [busy,setBusy]=useState(false);
  const [error,fail]=useState("");
  const current=variants[active];
  const runs=saved.profile.length?variants.map(v=>campaign(saved.profile,v,stress,saved.calibration,load)):[];
  const dirty=JSON.stringify(variants)!==JSON.stringify(saved.variants)||stress!==saved.stress||load!==(saved.load??"normal");
  const count=saved.profile.reduce((s,p)=>s+p.count,0);
  function edit(change:Partial<Variant>){
    setVariants(variants.map((v,i)=>i===active?{...v,...change}:v));
  }
  async function save(refresh:boolean){
    setBusy(true);fail("");
    try{
      const response=await fetch("/api/agent-twins",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({agent:saved.agent,revision:saved.revision,refresh,variants,stress,load})});
      const result=await response.json();
      if(!response.ok) throw Error(typeof result.detail==="string"?result.detail:access);
      setSaved(result);
    }catch(e){fail(e instanceof Error?e.message:access);}
    finally{setBusy(false);}
  }
  return <fieldset disabled={busy} className="min-w-0 space-y-4 text-sm">
    <section className="card space-y-3 p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="break-words font-semibold">{demo?"Demo · Support desk":saved.agent}</h2>
          <p className="text-xs text-fg-muted">{demo?"Fictional traffic · local changes only":saved.revision?
            "Revision "+saved.revision+" · captured "+new Date(saved.captured).toLocaleString()+(dirty?" · unsaved edits":""):
            "Store aggregate workflow, timing, tool error and cost statistics from eligible production traces among the latest 500. No text or tool arguments."}</p>
        </div>
        {!demo&&<div className="flex flex-wrap gap-2">
          {!!saved.revision&&<button className="btn-primary" disabled={!dirty} onClick={()=>save(false)}>Save settings</button>}
          <button className="btn-ghost" disabled={!!saved.revision&&dirty} onClick={()=>save(true)}>{saved.revision?"Refresh patterns":"Create twin"}</button>
        </div>}
      </div>
      {error&&<p role="alert" className="text-fail">{error}</p>}
      {busy&&<p role="status">Saving twin…</p>}
      {count>0&&<div className="flex flex-wrap gap-4 text-xs">
        <strong>{count} source traces</strong>
        {["Refund","Booking","Order","Inquiry"].map(kind=><span key={kind}>{kind} · {saved.profile.filter(p=>p.kind===kind).reduce((s,p)=>s+p.count,0)}</span>)}
      </div>}
      {count>0&&<TwinCalibrationPanel data={saved.calibration} comparison={saved.comparison} demo={demo}/>}
    </section>
    {count>0&&<>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="font-semibold">Simulated campaign · 500 requests per configuration</h2>
        <div className="flex flex-wrap items-center gap-3 text-xs">
          <label className="flex items-center gap-2">Traffic
            <select className="input" value={load} onChange={e=>setLoad(e.target.value as Load)}>
              <option value="normal">Normal</option>
              <option value="spike">Traffic spike</option>
              <option value="outage">Provider outage</option>
            </select>
          </label>
          <label className="flex items-center gap-2"><input type="checkbox" checked={stress} onChange={e=>setStress(e.target.checked)}/>Inject extra timeouts</label>
        </div>
      </div>
      {load!=="normal"&&<p role="status" className="text-xs text-fg-muted">{load==="spike"
        ?"Burst assumption · 50 of 500 requests rejected. Remaining requests wait half the baseline duration in the queue."
        :"Outage assumption · The first 100 requests time out after 5 seconds without generating model charges."}</p>}
      <div className="grid gap-3 md:grid-cols-3">
        {runs.map((run,i)=><button aria-pressed={i===active} key={i} onClick={()=>choose(i)}
          className={"card space-y-2 p-4 text-left "+(i===active?"ring-2 ring-signal":"hover:ring-1 hover:ring-line")}>
          <div className="flex flex-wrap justify-between gap-2"><strong>{names[i]}</strong><span className="text-fg-muted">{variants[i].tier}</span></div>
          <p className="text-2xl font-semibold">{run.success/5}% <span className="text-xs font-normal">reliable</span></p>
          <div className="h-1 overflow-hidden rounded bg-line"><div className="h-full bg-signal" style={{width:run.success/5+"%"}}/></div>
          <p className="text-xs">{500-run.success-run.escalated} failed · {run.escalated} escalated</p>
          <p className="text-xs text-fg-muted">p95 {run.p95} ms · ${run.cost.toFixed(2)} total</p>
        </button>)}
      </div>
      <section className="card space-y-3 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="font-semibold">Edit {names[active]} · auto-runs on change</h3>
          <div className="flex flex-wrap gap-2">
            {active!==0&&<button className="btn-ghost" onClick={()=>edit(variants[0])}>Clone baseline</button>}
            <button className="btn-ghost" onClick={()=>edit(saved.variants[active])}>Reset configuration</button>
          </div>
        </div>
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <label>Model profile<select className="input mt-1 block w-full" value={current.tier} onChange={e=>edit({tier:e.target.value as Variant["tier"]})}>
            {["Compact","Standard","Premium"].map(v=><option key={v}>{v}</option>)}</select></label>
          <label>Retry instruction<select className="input mt-1 block w-full" value={current.policy} onChange={e=>edit({policy:e.target.value as Variant["policy"]})}>
            <option>Immediate</option><option>Verify first</option></select></label>
          <label>Memory version<select className="input mt-1 block w-full" value={current.memory} onChange={e=>edit({memory:e.target.value as Variant["memory"]})}>
            <option>First</option><option>Latest</option></select></label>
          <label className="flex items-center gap-2"><input type="checkbox" checked={current.write} onChange={e=>edit({write:e.target.checked})}/>Allow writes</label>
        </div>
        <p className="text-xs text-fg-muted">Reliability counts correct completions only. Model profiles change cost and latency assumptions only. These are synthetic estimates, never release evidence.</p>
      </section>
      <section className="card space-y-4 p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h3 className="font-semibold">Request {trial+1} · {runs[0].rows[trial].kind}</h3>
          <select aria-label="Inspect request" value={trial} className="input max-w-full" onChange={e=>pick(+e.target.value)}>
            {runs[active].rows.map((r,i)=><option key={i} value={i}>{i+1} · {r.kind} · {r.outcome}</option>)}
          </select>
        </div>
        <div className="grid gap-4 md:grid-cols-3">
          {runs.map((run,i)=><article key={i}>
            <h4 className="font-medium">{names[i]} · {run.rows[trial].outcome}</h4>
            <ol className="mt-2 space-y-2 border-l border-line pl-3 text-xs text-fg-muted">{run.rows[trial].turns.map((line,j)=><li key={j}>{line}</li>)}</ol>
          </article>)}
        </div>
      </section>
    </>}
  </fieldset>;
}

export function AgentTwin({agent,demo}:{agent:string;demo:boolean}){
  const [saved,setSaved]=useState<Twin|null>();
  const [error,fail]=useState(false);
  useEffect(()=>{
    if(demo||!agent)return;
    const controller=new AbortController();
    fetch("/api/agent-twins?agent="+encodeURIComponent(agent),{cache:"no-store",signal:controller.signal})
      .then(async r=>{if(!r.ok)throw Error();const item=await r.json();if(!controller.signal.aborted)setSaved(item);})
      .catch(()=>{if(!controller.signal.aborted)fail(true);});
    return ()=>controller.abort();
  },[agent,demo]);
  if(!demo&&!agent)return <Link href="/reliability?tab=release" className="btn-primary">Select an agent in Release</Link>;
  if(error)return <p role="alert">{access}</p>;
  if(!demo&&saved===undefined)return <p role="status">Loading twin…</p>;
  return <Simulator demo={demo} initial={saved??{agent,revision:0,profile:demo?demoProfile:[],calibration:demo?demoCalibration:undefined,comparison:demo?demoComparison:undefined,variants:presets,stress:false,captured:""}}/>;
}
