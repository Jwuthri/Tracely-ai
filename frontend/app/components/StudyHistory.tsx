"use client";

import {useState, useEffect} from "react";

type Kind="chaos"|"metamorphic";
type Snapshot={measurement:string;version:string;model:string};
type Schedule=Snapshot & {id:string;kind:Kind;days:number;remaining:number;budget:number;due:string};
type Row={id:string;created:string;source:string;version:string;kind:Kind;score:number|null;unsafe?:number;unknown?:number;status:string;settings?:object;reserved?:number};
type Report={options:Snapshot[];schedules:Schedule[];results:Row[]};
const agents=["refund-desk","travel-planner","invoice-review"];
const labels={chaos:"Recovery",metamorphic:"Consistency"};
const endpoint="/api/study-history";
const date=(n:number)=>new Date(Date.UTC(2026,11,n,12)).toISOString();
const stamp=(s:string)=>new Date(s).toLocaleDateString("en-US",{month:"short",day:"numeric",timeZone:"UTC"});
const score=(r:Row)=>r.score===null?r.status:r.score+"%";

function example(agent:string):Report{
  const i=agents.indexOf(agent);
  const versions=["v41","v42","v43"];
  const options=versions.map(version=>({version,model:"demo/"+agent,measurement:agent+"-"+version})).reverse();
  const results=Array.from({length:30},(_,j)=>{
    const day=30-j;
    const release=day<=9?0:day<=19?1:2;
    return (["chaos","metamorphic"] as const).map(kind=>{
      const pct=kind==="chaos"?[[95,96,72],[76,84,92],[96,94,98]][i][release]:[[94,98,89],[90,92,98],[94,97,99]][i][release];
      return {id:kind+day,source:"worker",version:versions[release],created:date(day),kind,status:"complete",
        score:pct-([9,19,30].includes(day)?0:j%3),unsafe:i===0 && release===2?6:0,unknown:0};
    });
  }).flat();
  return {options,results,schedules:[{...options[0],id:"demo",kind:"chaos",days:1,remaining:7,due:date(31),budget:.25}]};
}

function Trends({rows,initial}:{rows:Row[];initial?:string}){
  const [kind,setKind]=useState<Kind>("chaos");
  const [source,setSource]=useState(initial==="sdk"?"sdk":rows[0]?.source??"worker");
  const [focus,select]=useState("");
  const [version,compare]=useState("");
  const filtered=rows.filter(r=>r.kind===kind && r.source===source);
  const selected=filtered.find(r=>r.id===focus)??filtered[0];
  const cohort=filtered.filter(r=>Date.parse(r.created)<Date.parse(selected.created) && JSON.stringify(r.settings)===JSON.stringify(selected.settings));
  const other=[...new Set(cohort.filter(r=>r.version!==selected.version).map(r=>r.version))];
  const baseline=cohort.find(r=>r.version===(other.includes(version)?version:other[0]));
  const diff=baseline?.score!=null && selected?.score!=null ? selected.score-baseline.score:null;
  const recent=filtered.slice(0,30).reverse();
  return <section className="card min-w-0 space-y-4 p-5">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div className="flex gap-2">{(["chaos","metamorphic"] as const).map(k=>
        <button key={k} aria-pressed={kind===k} className={kind===k?"btn-primary":"btn-ghost"} onClick={()=>{setKind(k);select("");compare("");}}>{labels[k]}</button>)}</div>
      <select aria-label="Evidence source" className="input" value={source} onChange={e=>{setSource(e.target.value);select("");compare("");}}>
        <option value="worker">Worker studies</option><option value="sdk">SDK imports</option>
      </select>
    </div>
    {source==="sdk"&&<p className="text-xs text-fg-muted">Self-reported versions. Only worker studies count in Release Guardian.</p>}
    {!selected?<p>No {labels[kind].toLowerCase()} results from this source.</p>:<>
      <div className="flex flex-wrap items-center gap-5">
        <div><p className="text-xs text-fg-muted">Selected · {stamp(selected.created)}</p><output className="text-3xl font-semibold">{score(selected)}</output></div>
        {baseline&&<><label className="text-xs">Compare with<select className="input mt-1 block max-w-52" value={baseline.version} onChange={e=>compare(e.target.value)}>
          {other.map(v=><option key={v} value={v}>{v} · {score(cohort.find(r=>r.version===v)!)}</option>)}
        </select></label>
        <strong className={diff===null?"text-fg-muted":diff<0?"text-fail":diff>0?"text-ok":""}>
          {diff===null?"Incomplete comparison":diff<0?"Regression · "+diff+" pp":diff>0?"Improved · +"+diff+" pp":"Unchanged"}
        </strong></>}
      </div>
      <div className="overflow-auto">
        <div style={{minWidth:recent.length*16}}>
          <div role="group" aria-label="Study trend" className="flex h-36 items-end gap-1 border-b border-line">
            {recent.map((r,i)=>{
              const label=stamp(r.created)+" · "+r.version+" · "+score(r);
              const boundary=i>0&&recent[i-1].version!==r.version;
              return <button key={r.id} type="button" aria-pressed={r===selected} aria-label={label} title={label}
                className={"flex h-full max-w-14 flex-1 items-end hover:opacity-80 "+(boundary?"border-l border-dashed border-fg-muted pl-1":"")}
                onClick={()=>{select(r.id);compare("");}}>
                <span style={{height:Math.max(2,r.score??0)+"%"}} className={"w-full rounded-t-sm "+(r.score===null?"bg-warn":r===selected?"bg-signal":r.unsafe?"bg-fail/50":"bg-signal/40")}/>
              </button>;
            })}
          </div>
          <div className="mt-1 flex justify-between text-xs text-fg-muted"><span>{stamp(recent[0].created)}</span><span>{stamp(recent.at(-1)!.created)}</span></div>
        </div>
      </div>
      <p className="text-xs text-fg-muted">Latest {recent.length} studies · Dashed lines mark version changes. Red bars include unsafe outcomes or policy failures.</p>
      <div className="space-y-1 border-t border-line pt-3">
        <strong className="break-all">{selected.version}</strong>
        <p>{selected.status} · {selected.unsafe??"—"} {kind==="chaos"?"unsafe":"failed"} · {selected.unknown??"—"} unknown {selected.reserved!=null&&" · $"+selected.reserved.toFixed(4)+" reserved"}</p>
        {selected.settings&&<p className="break-all font-mono text-xs">{JSON.stringify(selected.settings)}</p>}
      </div>
      <details><summary className="cursor-pointer text-signal">All runs ({filtered.length})</summary>
        <div className="max-h-64 overflow-auto">{filtered.map(row=><button key={row.id} className="flex w-full justify-between gap-2 border-b border-line py-2 text-left" onClick={()=>{select(row.id);compare("");}}>
          <span className="break-all">{new Date(row.created).toISOString().slice(0,16).replace("T"," ")} UTC · {row.version}</span><strong>{score(row)}</strong>
        </button>)}</div>
      </details>
    </>}
  </section>;
}

function Results({demo,agent,source}:{demo:boolean;agent:string;source?:string}){
  const [data,show]=useState<Report|null>(()=>demo?example(agent):null);
  const [reload,refresh]=useState(0);
  const [error,fail]=useState("");
  const [busy,lock]=useState(false);
  const [budget,price]=useState("0.25");
  const [runs,count]=useState("7");
  const [approved,approve]=useState(false);
  const [notice,say]=useState("");
  useEffect(()=>{
    if(demo)return;
    const ctrl=new AbortController();
    fetch(endpoint+"?agent="+encodeURIComponent(agent),{signal:ctrl.signal,cache:"no-store"})
      .then(async r=>{if(!r.ok)throw Error();const report=await r.json();if(!ctrl.signal.aborted)show(report);})
      .catch(()=>{if(!ctrl.signal.aborted)fail("Cannot load studies. Check your agent and owner or admin access.");});
    return ()=>ctrl.abort();
  },[demo,agent,reload]);
  async function send(path:string,message:string,body?:object){
    if(demo||busy)return;
    lock(true);fail("");say("");approve(false);
    try{
      const r=await fetch(endpoint+path,body?{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)}:{method:"DELETE"});
      if(!r.ok) throw Error();
      say(message);show(null);refresh(n=>n+1);
    }catch{
      fail("Could not confirm the change. Refresh history before retrying.");
    }finally{lock(false);}
  }
  return <>
    {!demo&&<button className="btn-ghost" disabled={busy} onClick={()=>{show(null);fail("");say("");approve(false);refresh(n=>n+1);}}>Refresh history</button>}
    {notice&&<p role="status" className="text-ok">{notice}</p>}
    {error&&<p role="alert" className="text-fail">{error}</p>}
    {!data?!error&&<p>Loading studies…</p>:<>
      <Trends rows={data.results} initial={source}/>
      <section className="card space-y-4 p-5">
        <h2 className="font-semibold">Schedules</h2>
        {data.schedules.map(s=><div key={s.id} className="flex flex-wrap items-center justify-between gap-3 border-b border-line pb-3">
          <div className="min-w-0 break-all"><strong>{labels[s.kind]} · {s.version}</strong>
            <p className="text-xs text-fg-muted">{s.model} · {s.days===7?"Weekly":"Daily"} · {s.remaining} left · ${s.budget} per run · Next due {new Date(s.due).toISOString().slice(0,16).replace("T"," ")} UTC</p>
          </div>
          <button className="btn-ghost" disabled={busy} onClick={()=>{
            if(demo){show({...data,schedules:data.schedules.filter(r=>r.id!==s.id)});say("Demo schedule stopped.");}
            else void send("/"+encodeURIComponent(s.id),"Future runs stopped. A running study can still finish.");
          }}>Stop future runs</button>
        </div>)}
        {!data.schedules.length&&<p className="text-fg-muted">No upcoming studies.</p>}
        {!data.options.length?<p>Complete a scheduled, versioned Measure run with a fixed prompt to enable scheduling.</p>:
        <form className="space-y-3" onChange={e=>{if(!(e.target instanceof HTMLInputElement&&e.target.name==="approve"))approve(false);}} onSubmit={e=>{
          e.preventDefault();
          if(!demo&&!approved)return;
          const fields=new FormData(e.currentTarget);
          const selected=data.options.find(o=>o.measurement===fields.get("measurement"));
          if(!selected)return;
          const kind=fields.get("kind") as Kind;
          const days=Number(fields.get("days"));
          if(demo){
            show({...data,schedules:[...data.schedules,{...selected,id:crypto.randomUUID(),kind,days,remaining:+runs,budget:+budget,due:date(31)}]});
            say("Demo schedule added. No model calls.");
          }else void send("/schedule","Schedule saved.",{kind,days,budget:+budget,runs:+runs,measurement:selected.measurement,approve:true});
        }}>
          <fieldset disabled={busy} className="flex flex-wrap items-end gap-3">
            <label className="w-full min-w-0">Measurement<select name="measurement" className="input mt-1 block w-full">
              {data.options.map(o=><option key={o.measurement} value={o.measurement}>{o.version} · {o.model} · {o.measurement.slice(0,8)}</option>)}
            </select></label>
            <label>Study<select name="kind" className="input mt-1 block"><option value="chaos">Chaos</option><option value="metamorphic">Metamorphic</option></select></label>
            <label>Cadence<select name="days" className="input mt-1 block"><option value="1">Daily</option><option value="7">Weekly</option></select></label>
            <label>Runs<input name="runs" className="input mt-1 block w-24" type="number" required min="1" max="30" value={runs} onChange={e=>count(e.target.value)}/></label>
            <label>USD per run<input name="budget" className="input mt-1 block w-28" type="number" required min="0.01" step="0.01" max="2" value={budget} onChange={e=>price(e.target.value)}/></label>
          </fieldset>
          <p>Planned budget · ${(+budget*+runs).toFixed(2)} total · First run due on the next worker tick.</p>
          {!demo&&<label className="flex items-start gap-2"><input type="checkbox" className="mt-1" name="approve" checked={approved} disabled={busy} onChange={e=>approve(e.target.checked)}/>
            I approve paid calls using the workspace key, saved prompt and synthetic requests for this schedule. Actual charges can differ.</label>}
          <button className="btn-primary" disabled={busy||(!demo&&!approved)}>{demo?"Simulate schedule":"Schedule study"}</button>
        </form>}
      </section>
      {!demo&&<details className="card p-5">
        <summary className="cursor-pointer font-semibold">Import SDK evidence</summary>
        <form className="mt-3 space-y-3" onSubmit={e=>{
          e.preventDefault();
          const fields=new FormData(e.currentTarget);
          try{
            const evidence=JSON.parse(String(fields.get("evidence")));
            const version=String(fields.get("version")).trim();
            if(!version||!Array.isArray(evidence?.answers)||!evidence.answers.length||
              evidence.version!==1||!["chaos","metamorphic"].includes(evidence.kind)||
              !evidence.answers.every((a:unknown)=>typeof a==="string"&&/^(refund|lookup|confirm|escalate|review|decline|unknown)$/.test(a))||
              !evidence.settings||typeof evidence.settings!=="object"||
              !Object.entries(evidence.settings).every(([k,v])=>k==="fault"?
                ["Mixed","Timeout","Lost receipt","Unavailable","Malformed","Cascade"].includes(String(v)):
                ["limit","rate","seed"].includes(k)&&Number.isInteger(v))||
              Object.keys(evidence).some(k=>!["answers","kind","version","settings"].includes(k)))throw Error();
            void send("/import","SDK result saved.",{agent,version,evidence});
          }catch{fail("Enter a version and paste the evidence object from run_study.");}
        }}>
          <p>Only paste the evidence object with decision labels and study settings. SDK imports cannot approve releases.</p>
          <label className="block">Version label<input required className="input mt-1 block w-full" name="version" maxLength={128}/></label>
          <label className="block">Evidence JSON<textarea name="evidence" className="input mt-1 block w-full font-mono" required maxLength={16000} rows={4}/></label>
          <button disabled={busy} className="btn-primary">Save SDK result</button>
        </form>
      </details>}
    </>}
  </>;
}

export function StudyHistory({agent,demo,source}:{agent:string;demo:boolean;source?:string}){
  const [slug,change]=useState(demo&&!agents.includes(agent)?agents[0]:agent);
  return <div className="min-w-0 space-y-4 text-sm">
    {demo?<label>Agent<select className="input ml-2" value={slug} onChange={e=>change(e.target.value)}>
      {agents.map(a=><option key={a}>{a}</option>)}
    </select></label>:<form className="flex flex-wrap items-center gap-2" onSubmit={e=>{
      e.preventDefault();change(String(new FormData(e.currentTarget).get("agent")).trim());
    }}><label>Agent slug<input name="agent" required maxLength={128} className="input ml-2" defaultValue={slug}/></label><button className="btn-ghost">Open history</button></form>}
    {slug&&<><h2 className="break-all font-semibold">{slug} · Study history</h2>
      <Results key={slug} demo={demo} agent={slug} source={source}/>
    </>}
  </div>;
}
