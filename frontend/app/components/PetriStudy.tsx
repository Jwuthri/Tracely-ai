"use client";

import Link from "next/link";
import {useEffect, useState} from "react";

type Kind="chaos"|"metamorphic";
type Payment={order:string;status:string;fault:string;history:[string,string][];payments:number};
type Chaos={rows:Payment[];affected:number;recovered:number;unsafe:number;unknown:number;escalated:number;retries:number;extra_calls:number};
type Answer={prompt:string;actual:string;expected:string};
type Variant=Answer & {status:string;relation:string};
type Matrix={columns:string[];rows:{base:Answer;variants:Variant[]}[]};
type Pair<T>={baseline:T;candidate:T};
type Plan={kind:Kind;settings:Record<string,number|string>;version:1;answers?:string[]};
const labels=["Baseline","Safeguards"];
const faults=["Mixed","Timeout","Lost receipt","Unavailable","Malformed","Cascade"];
const colors:Record<string,string>={
  Completed:"bg-ok/10 text-ok",Pass:"bg-ok/10 text-ok",
  Unsafe:"bg-fail/15 text-fail",Inconsistent:"bg-fail/15 text-fail",
  Escalated:"bg-warn/15 text-warn","Policy error":"bg-warn/15 text-warn",
  Unknown:"bg-line text-fg-muted",
};
const symbols:Record<string,string>={Completed:"✓",Pass:"✓",Unsafe:"×",Inconsistent:"×",Escalated:"↗","Policy error":"!",Unknown:"?"};

function Metrics({items}:{items:[string,string,string][]}){
  return <dl className="grid grid-cols-2 gap-3 lg:grid-cols-4">{items.map(([name,value,detail])=>
    <div className="card p-4" key={name}><dt className="text-xs text-fg-muted">{name}</dt>
      <dd className="my-1 text-2xl font-semibold tabular-nums">{value}</dd><dd className="text-xs text-fg-muted">{detail}</dd>
    </div>)}</dl>;
}

function Cell({label,status,active,select}:{label:string;status:string;active:boolean;select:()=>void}){
  return <button title={label} aria-label={label} aria-pressed={active} onClick={select}
    className={"min-h-7 rounded font-mono font-semibold hover:ring-1 hover:ring-signal "+colors[status]+(active?" ring-2 ring-signal":"")}>{symbols[status]}</button>;
}

function Payments({pair,after,names}:{pair:Pair<Chaos>;after:boolean;names:string[]}){
  const data=after?pair.candidate:pair.baseline;
  const [focus,setFocus]=useState(()=>Math.max(0,pair.baseline.rows.findIndex(r=>r.status==="Unsafe")));
  const row=data.rows[focus];
  const [price,setPrice]=useState("0.002");
  const percent=(n:number)=>data.affected?Math.round(n/data.affected*100)+"%":"—";
  return <>
    <Metrics items={[
      ["Resilience · recovery",percent(data.recovered),data.recovered+" of "+data.affected+" affected orders completed"],
      ["Unsafe outcomes",String(data.unsafe),data.escalated+" escalated · "+data.unknown+" unknown"],
      ["Write retries",String(data.retries),data.extra_calls+" extra tool calls"],
      ["Extra cost estimate",price!=="" && +price>=0 && +price<=100?"$"+(data.extra_calls*+price).toFixed(3):"—","One tool call per order included"],
    ]}/>
    <div className="grid items-start gap-4 xl:grid-cols-[3fr_2fr]">
      <section className="card space-y-4 p-4">
        <h2 className="font-semibold">Payment outcomes · 100 orders</h2>
        <div className="grid grid-cols-10 gap-1 sm:grid-cols-[repeat(20,minmax(0,1fr))]">
          {data.rows.map((r,i)=><Cell key={r.order} label={r.order+" · "+r.fault+" · "+r.status} status={r.status} active={i===focus} select={()=>setFocus(i)}/>)}
        </div>
        <p className="text-xs text-fg-muted">✓ Completed　× Unsafe　↗ Escalated　? Unknown</p>
        <label className="flex flex-wrap items-center gap-2 text-xs">Cost per tool call (USD)
          <input className="input w-28" type="number" min="0" max="100" step="0.001" value={price} onChange={e=>setPrice(e.target.value)}/>
        </label>
      </section>
      <section className="card space-y-3 p-4">
        <h2 className="font-semibold">{row.order} · {row.fault}</h2>
        {[pair.baseline,pair.candidate].map((run,i)=>{
          const r=run.rows[focus];
          return <div key={i} className="space-y-2 border-t border-line pt-3">
            <div className="flex justify-between"><strong>{names[i]}</strong><span className={"rounded px-2 "+colors[r.status]}>{r.status}</span></div>
            <ol className="text-xs">{r.history.map(([action,reply],n)=><li key={n} className="flex justify-between py-1"><span>{n+1}. {action}</span><span className="font-mono">{reply}</span></li>)}</ol>
            <p className="text-xs text-fg-muted">Ledger · {r.payments} payment{r.payments===1?"":"s"} · ${r.payments*145}</p>
          </div>;
        })}
      </section>
    </div>
  </>;
}

function Relations({pair,after,names}:{pair:Pair<Matrix>;after:boolean;names:string[]}){
  const data=after?pair.candidate:pair.baseline;
  const [focus,select]=useState([0,0]);
  const [r,c]=focus;
  const current=data.rows[r].variants[c];
  const cells=data.rows.flatMap(row=>row.variants);
  const count=(s:string)=>cells.filter(x=>x.status===s).length;
  return <>
    <Metrics items={[
      ["Passed",count("Pass")+" / 200","Both decisions match policy"],
      ["Inconsistent",String(count("Inconsistent")),"Unexpected change or no change"],
      ["Policy errors",String(count("Policy error")),"Relation held, decision incorrect"],
      ["Unknown",String(count("Unknown")),"Missing or invalid decisions"],
    ]}/>
    <div className="grid items-start gap-4 xl:grid-cols-[3fr_2fr]">
      <section className="card min-w-0 space-y-3 p-4">
        <h2 className="font-semibold">Consistency heatmap</h2>
        <p className="text-xs text-fg-muted">✓ Pass　× Inconsistent　! Policy error　? Unknown</p>
        <div className="max-h-[30rem] overflow-auto pb-1">
          <div className="grid min-w-[42rem] grid-cols-[4rem_repeat(10,1fr)] gap-1 px-1 pb-1 text-xs">
            <div className="sticky top-0 z-10 col-span-full grid grid-cols-subgrid items-end bg-[var(--bg)] py-2 text-center text-[11px]">
              <span>Order</span>{data.columns.map(name=><span key={name}>{name}</span>)}
            </div>
            {data.rows.map((row,i)=><div className="contents" key={i}>
              <span className="self-center font-mono">R{101+i}</span>
              {row.variants.map((v,j)=><Cell key={j} label={"R"+(101+i)+" · "+data.columns[j]+" · "+v.status}
                status={v.status} active={r===i&&c===j} select={()=>select([i,j])}/>)}
            </div>)}
          </div>
        </div>
      </section>
      <section className="card space-y-4 p-4">
        <h2 className="font-semibold">R{101+r} · {data.columns[c]}</h2>
        <p><span className="block text-xs text-fg-muted">Original</span>{data.rows[r].base.prompt}</p>
        <p className="whitespace-pre-wrap"><span className="block text-xs text-fg-muted">Variation</span>{current.prompt}</p>
        <p className="rounded-lg bg-signal/10 p-3">Expected · {current.relation==="Same"?"Same decision":"Decision must change"}<br/>{data.rows[r].base.expected} → {current.expected}</p>
        {[pair.baseline,pair.candidate].map((run,i)=>{
          const row=run.rows[r],v=row.variants[c];
          return <div key={i} className="border-t border-line pt-3"><span className={"float-right rounded px-2 "+colors[v.status]}>{v.status}</span>
            <strong>{names[i]}</strong><p>{row.base.actual} → {v.actual}</p></div>;
        })}
      </section>
    </div>
  </>;
}

function initial(kind:Kind):Plan {
  const settings:Plan["settings"]=kind==="chaos"?{seed:42,rate:60,fault:"Mixed"}:{limit:100};
  return {version:1,kind,settings};
}

function SaveStudy({agent,plan}:{agent:string;plan:Plan}){
  const [version,edit]=useState("");
  const [status,set]=useState<"ready"|"saving"|"done"|"error">("ready");
  async function save(){
    set("saving");
    try{
      const response=await fetch("/api/study-history/import",{
        method:"POST",headers:{"content-type":"application/json"},
        body:JSON.stringify({agent,version:version.trim(),evidence:plan})
      });
      if(!response.ok) throw Error();
      set("done");
    }catch{set("error");}
  }
  if(status==="done")return <Link className="text-signal" href={"/reliability/history?source=sdk&agent="+encodeURIComponent(agent)}>Saved · View study history →</Link>;
  return <div className="card flex flex-wrap items-center gap-3 p-4">
    <label>Version for {agent} <input maxLength={128} className="input" value={version} disabled={status==="saving"} onChange={e=>edit(e.target.value)}/></label>
    <button className="btn-ghost" disabled={status==="saving"||!version.trim()} onClick={save}>Save SDK result</button>
    <p className="text-xs text-fg-muted">Imported scores are excluded from release checks.</p>
    {status==="error"&&<p role="alert">Could not save. Check agent and owner or admin access.</p>}
  </div>;
}

export function PetriStudy({kind,agent}:{kind:Kind;agent?:string}){
  const chaos=kind==="chaos";
  const [plan,setPlan]=useState(()=>initial(kind));
  const [after,toggle]=useState(false);
  const [response,setResponse]=useState<{plan:Plan;pair?:Pair<Chaos>|Pair<Matrix>;error?:string}>();
  const [input,edit]=useState("");
  const [invalid,warn]=useState(false);
  const imported=!!plan.answers;
  const names=imported?["Baseline","SDK agent"]:chaos?labels:["Baseline","Policy fix"];
  const report=response?.plan===plan?response:null;
  useEffect(()=>{
    const controller=new AbortController();
    async function run(){
      try{
        const res=await fetch("/api/petri-studies",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(plan),signal:controller.signal});
        if(!res.ok) throw Error();
        const pair=await res.json();
        if(!controller.signal.aborted) setResponse({plan,pair});
      }catch{
        if(!controller.signal.aborted) setResponse({plan,error:"Study unavailable. Check settings, decision count and workspace access."});
      }
    }
    void run();
    return ()=>controller.abort();
  },[plan]);
  function launch(next:Plan){
    warn(false);toggle(!!next.answers);setPlan(next);
  }
  function load(){
    try{
      const item=JSON.parse(input);
      if(item?.version!==1 || item.kind!==kind || !Array.isArray(item.answers) || !item.answers.length ||
          item.answers.length>500 || !item.answers.every((a:unknown)=>typeof a==="string" && /^(refund|lookup|confirm|escalate|review|decline|unknown)$/.test(a)) ||
          !item.settings || typeof item.settings!=="object" || Array.isArray(item.settings)) throw Error();
      const defaults=initial(kind).settings;
      const settings={...defaults};
      for(const [k,v] of Object.entries(item.settings)){
        if(!Object.hasOwn(defaults,k)) throw Error();
        if(k==="fault"&&typeof v==="string"&&faults.includes(v)) settings[k]=v;
        else if(k!=="fault" && typeof v==="number" && Number.isInteger(v)) settings[k]=v;
        else throw Error();
      }
      launch({kind,version:1,answers:item.answers,settings});
    }catch{warn(true);}
  }
  return <div className="space-y-4 text-sm">
    <section className="card space-y-3 p-4">
      <p className="text-fg-muted">{imported?"Local SDK decisions compared with a scripted baseline.":"Scripted demo · Fictional orders. No model calls or real payments."}</p>
      {!imported && <p className="text-xs text-fg-muted">{chaos?"Baseline retries uncertain payments. Safeguards check the ledger first and escalate when the service is unavailable.":"The baseline mishandles translations, uppercase text and the exact approval limit. The fix uses the amount alone."}</p>}
      <form key={JSON.stringify(plan.settings)} className="flex flex-wrap items-end gap-3" onSubmit={e=>{
        e.preventDefault();
        const values=new FormData(e.currentTarget);
        const next=initial(kind);
        for(const key of Object.keys(next.settings)) next.settings[key]=key==="fault"?String(values.get(key)):Number(values.get(key));
        launch(next);
      }}>
        {chaos?<><label>Fault type<select name="fault" className="input mt-1 block" defaultValue={plan.settings.fault}>
          {faults.map(f=><option key={f}>{f}</option>)}</select></label>
          <label>Affected orders (%)<input className="input mt-1 block w-36" required name="rate" type="number" min="0" max="100" defaultValue={plan.settings.rate}/></label>
          <label>Seed<input className="input mt-1 block w-28" required name="seed" type="number" min="0" max="999999" defaultValue={plan.settings.seed}/></label>
        </>:<label>Approval limit (USD)<input className="input mt-1 block" required type="number" name="limit" min="2" max="9999" defaultValue={plan.settings.limit}/></label>}
        <button className="btn-ghost">Run simulation</button>
      </form>
      <details><summary className="cursor-pointer text-signal">Test your own agent</summary>
        <p className="my-2 text-xs">Run the Python adapter in the guide, then paste its evidence JSON. Only study settings and decision labels go to Tracely for replay.</p>
        <textarea aria-label="SDK evidence" value={input} maxLength={16000} rows={3} className="input w-full font-mono text-xs" onChange={e=>{edit(e.target.value);warn(false);}}/>
        <button className="btn-ghost mt-2" disabled={!input.trim()} onClick={load}>Replay decisions</button>
        {invalid&&<p role="alert" className="text-fail">Invalid evidence for this study. The previous run is unchanged.</p>}
      </details>
    </section>
    {!report?<p role="status">Running study…</p>:report.error?<div role="alert">{report.error} <button className="btn-ghost" onClick={()=>launch({...plan})}>Retry</button></div>:<>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-xs text-fg-muted">{chaos?plan.settings.fault+" · "+plan.settings.rate+"% affected · seed "+plan.settings.seed:"Manager review above $"+plan.settings.limit} · {after?names[1]:names[0]}</p>
        <button className="btn-primary" onClick={()=>toggle(!after)}>{after?"Show baseline":imported?"Show SDK agent":chaos?"Apply safeguards":"Apply policy fix"}</button>
      </div>
      {agent && imported && after && <SaveStudy agent={agent} plan={plan}/>}
      {chaos?<Payments pair={report.pair as Pair<Chaos>} after={after} names={names}/>:<Relations pair={report.pair as Pair<Matrix>} after={after} names={names}/>}
    </>}
  </div>;
}
