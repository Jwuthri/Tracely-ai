"use client";

import {useEffect,useRef,useState} from "react";
import {cancellation,readFlow,simulate,type Flow} from "./scenarioFlow";
import {collections,draftFor,examples,type Incident} from "./libraryStarters";

export type Saved={title:string;id:string;series:string;revision:number;flow:Flow};
type Page={project:string;versions:Saved[];pinned:Saved|null;more:boolean;incidents:Incident[]};
const endpoint="/api/scenario-library";
const first={id:"v1",series:"retry",title:"Refund desk · lost receipt",revision:1,flow:cancellation};
const sample:Page={
  project:"demo",pinned:null,more:false,incidents:examples,
  versions:[{...first,id:"v2",revision:2,flow:{...cancellation,deduplicate:true}},first],
};
const all=Object.values(collections).flatMap(s=>Object.values(s));

async function request<T>(url:string,body?:unknown):Promise<T>{
  const res=await fetch(url,body?{
    method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body),
  }:{cache:"no-store"});
  const data=await res.json();
  if(!res.ok) throw Error(typeof data.detail==="string"?data.detail:"Check the scenario fields and try again.");
  return data;
}

function download(flows:Flow[]){
  const link=document.createElement("a");
  link.href=URL.createObjectURL(new Blob([JSON.stringify(flows,null,2)],{type:"application/json"}));
  link.download="suite.json";
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),1000);
}

type Props={
  flow:Flow;demo:boolean;expanded:boolean;pin?:string;title:string;base?:Saved;saving:boolean;
  name:(value:string)=>void;lock:(value:boolean)=>void;setBase:(saved:Saved)=>void;
  load:(flow:Flow,title:string,base?:Saved)=>void;
};

export function ScenarioLibrary({demo,expanded,pin,flow,title,base,saving,name,load,lock,setBase}:Props){
  const [open,toggle]=useState(expanded||!!pin);
  const [tab,view]=useState(pin?"Saved":"Templates");
  const [sector,pick]=useState(Object.keys(collections)[0]);
  const [page,pageTo]=useState(0);
  const [data,set]=useState<Page|null>(demo?sample:null);
  const [reload,refresh]=useState(0);
  const [message,tell]=useState("");
  const [error,warn]=useState("");
  const [suite,choose]=useState<Saved[]>([]);
  const [shared,share]=useState(pin);
  const workspace=useRef<string|null>(null);

  useEffect(()=>{
    if(demo||!open) return;
    let current=true;
    set(null);
    warn("");
    const query=new URLSearchParams({page:String(page)});
    if(shared) query.set("pin",shared);
    request<Page>(endpoint+"?"+query).then(results=>{
      if(!current) return;
      if(workspace.current&&workspace.current!==results.project){
        warn("The workspace changed. Reload this page before saving.");
        return;
      }
      workspace.current=results.project;
      set(results);
    }).catch(e=>{if(current) warn(e.message);});
    return ()=>{current=false;};
  },[demo,open,page,reload,shared]);

  function edit(item:{title:string;flow:Flow},version?:Saved){
    load(item.flow,item.title,version);
    tell("");warn("");
    toggle(false);
  }

  async function save(copy=false){
    if(!data||saving) return;
    lock(true);warn("");tell("");
    try{
      const parent=copy?undefined:base;
      const body={title:copy?title.trim().slice(0,93)+" · copy":title.trim(),base:parent?.id,project:data.project,flow};
      readFlow(JSON.stringify(flow));
      let saved:Saved;
      if(demo){
        if(parent&&data.versions.some(v=>v.series===parent.series&&v.revision>parent.revision)){
          throw Error("A newer revision exists. Open it or save a copy.");
        }
        const id="example-"+data.versions.length;
        saved={...body,id,series:parent?.series??id,revision:(parent?.revision??0)+1};
        set({...data,versions:[saved,...data.versions]});
      }else{
        saved=await request<Saved>(endpoint,body);
        pageTo(0);refresh(n=>n+1);
      }
      setBase(saved);name(saved.title);view("Saved");
      tell("Saved v"+saved.revision+(demo?" in this demo until reload.":" for workspace members."));
    }catch(e){warn(e instanceof Error&&e.message?e.message:"Check the scenario fields before saving.");}
    finally{lock(false);}
  }

  function row(v:Saved){
    const included=suite.some(x=>x.id===v.id);
    return <div key={v.id} className="flex flex-wrap items-center gap-2 border-b border-line py-2">
      <input aria-label={"Include "+v.title+" v"+v.revision+" in suite"} type="checkbox" checked={included} disabled={!included&&suite.length>=100}
        onChange={()=>choose(included?suite.filter(x=>x.id!==v.id):[...suite,v])}/>
      <span className="min-w-0 flex-1 break-words">{v.title} · v{v.revision}</span>
      {!demo&&<a href={"/reliability/builder?version="+encodeURIComponent(v.id)} target="_blank" rel="noreferrer"
        className="text-signal underline">Version link</a>}
      <button className="btn-ghost" onClick={()=>edit(v,v)}>Open</button>
    </div>;
  }

  return <section className="card min-w-0 p-4">
    <button className="flex w-full flex-wrap items-center justify-between gap-2 text-left" aria-expanded={open}
      disabled={saving} onClick={()=>{toggle(!open);tell("");}}>
      <span className="font-semibold">Scenario library <span className="font-normal text-fg-muted">· {all.length} templates</span></span>
      <span className="min-w-0 break-words text-xs text-signal">{open?"Close ↑":(title||"Untitled")+(base?" · v"+base.revision:"")+" · Browse & save ↓"}</span>
    </button>
    {open&&<fieldset disabled={saving} className="mt-4 min-w-0 space-y-3 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <input aria-label="Scenario name" value={title} maxLength={100} onChange={e=>{name(e.target.value);tell("");}}
          className="input min-w-0 flex-1" placeholder="Name this workflow"/>
        <button className="btn-primary" disabled={!title.trim()||!data} onClick={()=>save()}>{saving?"Saving…":base?"Save new version":"Save scenario"}</button>
        {base&&<button className="btn-ghost" disabled={!title.trim()||!data} onClick={()=>save(true)}>Save a copy</button>}
      </div>
      <p className="text-fg-muted">{demo?"Demo saves last until reload.":"Saved versions are visible to this workspace. Use fictional data."} Opening a scenario replaces unsaved edits.</p>
      {message&&<p className="text-ok" aria-live="polite">{message}</p>}
      {error&&<p role="alert" className="text-warn">{error} {!demo&&<button className="underline" onClick={()=>{share(undefined);refresh(n=>n+1);}}>Refresh library</button>}</p>}
      <div className="flex flex-wrap items-center gap-1 border-b border-line">
        {["Templates","Saved","Incidents"].map(label=><button key={label} aria-pressed={tab===label}
          className={"border-b-2 px-3 py-2 font-medium "+(tab===label?"border-signal text-signal":"border-transparent text-fg-muted")}
          onClick={()=>view(label)}>{label}</button>)}
      </div>
      {tab==="Templates"?<>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <select className="input" aria-label="Collection" value={sector} onChange={e=>pick(e.target.value)}>
            {Object.keys(collections).map(name=><option key={name}>{name}</option>)}
          </select>
          <button className="btn-ghost" onClick={()=>download(all)}>Download all {all.length} as suite</button>
        </div>
        <p className="text-fg-muted">Each sector uses the flight simulator’s transaction tools. A seat hold models inventory and a ticket models fulfillment.</p>
        <div className="grid gap-2 sm:grid-cols-2">
          {Object.entries(collections[sector]).map(([title,flow])=><button key={title} className="rounded-lg border border-line p-3 text-left hover:border-signal"
            onClick={()=>edit({title,flow})}>
            <strong>{title}</strong>
            <span className="mt-1 block text-fg-muted">{flow.steps.length} steps · ${flow.amount} · {simulate(flow).status}</span>
          </button>)}
        </div>
      </>:!data?(!error&&<p>Loading workspace…</p>):tab==="Saved"?<>
        <p className="text-fg-muted">Select up to 100 saved versions for a suite. {!demo&&"Share a version link to open that exact snapshot in this workspace."}</p>
        {data.pinned&&<div className="rounded-lg bg-signal/5 p-2"><strong>Shared version</strong>{row(data.pinned)}</div>}
        <div className="max-h-64 overflow-auto">
          {data.versions.filter(v=>v.id!==data.pinned?.id).map(row)}
          {!data.versions.length&&<p>No saved versions yet. Save your first workflow above.</p>}
        </div>
        <div className="flex flex-wrap gap-2">
          {page>0&&<button className="btn-ghost" onClick={()=>pageTo(page-1)}>Newer</button>}
          {data.more&&<button className="btn-ghost" onClick={()=>pageTo(page+1)}>Older</button>}
          <button className="btn-ghost" disabled={!suite.length} onClick={()=>download(suite.map(v=>v.flow))}>Download suite ({suite.length})</button>
        </div>
      </>:<>
        <p className="text-fg-muted">Up to ten recent open incidents. A matching signal suggests a fictional starting point. Review the draft before saving.</p>
        {!data.incidents.length&&<p>No open incidents in this workspace.</p>}
        <div className="max-h-64 overflow-auto">
          {data.incidents.map(i=>{
            const draft=draftFor(i);
            return <div className="flex flex-wrap items-center gap-2 border-b border-line py-3" key={i.id}>
              <div className="min-w-0 flex-1 break-words"><strong>{i.name}</strong>
                <p className="text-fg-muted">{i.summary}</p><p>{draft?.title??"No matching transaction template"}</p></div>
              {draft&&<button className="btn-ghost" onClick={()=>edit(draft)}>Open draft</button>}
            </div>;
          })}
        </div>
      </>}
      {tab!=="Incidents"&&<details className="text-fg-muted">
        <summary className="cursor-pointer">Test a suite with your own adapter</summary>
        <p className="my-2">From a Tracely source checkout with Node 22.18+, run</p>
        <code className="break-all">node scripts/run-scenarios.mjs suite.json -- python adapter.py</code>
        <a href="https://doc.tracely-ai.com/product/scenario-ci" className="ml-2 text-signal underline">Adapter guide</a>
      </details>}
    </fieldset>}
  </section>;
}
