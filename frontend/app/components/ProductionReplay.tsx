"use client";

import { useState } from "react";
import { incidentDemo } from "@/app/lib/incidentDemo";
import { branch, policies, memories, responses, replay, regression, type Change, type Checkpoint } from "@/app/lib/productionReplay";

type Row = {name:string; change:Change};

function download(data:unknown){
  const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:"application/json"}));
  const a=document.createElement("a");
  a.href=url;
  a.download="replay-regression.json";
  a.click();
  URL.revokeObjectURL(url);
}

export function ProductionReplay({events,demo}:{events:Checkpoint[];demo:boolean}){
  const at=demo?2:0;
  const [draft,setDraft]=useState<Change>({...branch(at),policy:policies[1]});
  const [rows,setRows]=useState<Row[]>(demo?[
    {name:"Check ledger",change:draft},
    {name:"Escalate",change:{...branch(at),policy:policies[2]}},
    {name:"Deny retry",change:{...branch(at),deny:true}},
    {name:"Receipt restored",change:{...branch(1),response:"Success",policy:policies[4]}},
    {name:"Retry offline",change:{...branch(at),response:"Service offline"}},
  ]:[]);
  const [selected,select]=useState(0);
  const baseline={name:"Original",change:branch(0)};
  const active=rows[selected]??baseline;
  const result=replay(events,active.change);
  const next=events.findIndex((e,i)=>i>=draft.at && e.op>0);
  function update(patch:Partial<Change>){setDraft({...draft,...patch});}
  function add(){
    const updated=[{name:"Branch "+(rows.length+1),change:draft},...rows];
    setRows(updated);
    select(0);
  }
  const canExport=active!==baseline && result.outcome==="Completed" && active.change.memory!=="Receipt confirmed" &&
    result.steps.some(s=>s==="Success" || s==="Reused");
  return <div className="space-y-4 text-sm">
    {demo&&<div className="rounded-xl border border-line bg-ink-800/50 p-4">
      <span className="font-mono text-xs text-fg-muted">Demo · {incidentDemo.id} · {incidentDemo.agent} · {incidentDemo.order}</span>
      <p className="mt-1">The ${incidentDemo.amount} refund went through. A missing receipt prompted a second refund.</p>
    </div>}
    <div className="card space-y-4 p-5">
      <h2 className="font-semibold">Branch from a checkpoint</h2>
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <label>Checkpoint<select className="input mt-1 w-full" value={draft.at}
          onChange={e=>update({at:+e.target.value,deny:false,memory:"Recorded",response:"Recorded"})}>
          {events.map((e,i)=><option value={i} key={i}>{i+1}. {e.label}</option>)}
        </select></label>
        <label>Prompt instruction<select className="input mt-1 w-full" value={draft.policy}
          onChange={e=>update({policy:e.target.value as Change["policy"]})}>
          {policies.map(p=><option key={p}>{p}</option>)}
        </select></label>
        <label>Memory<select className="input mt-1 w-full" disabled={next<0} value={draft.memory}
          onChange={e=>update({memory:e.target.value as Change["memory"],policy:policies[4]})}>
          {memories.map(p=><option key={p}>{p}</option>)}
        </select></label>
        <label>Tool response<select className="input mt-1 w-full" disabled={next<0 || draft.deny} value={draft.response}
          onChange={e=>update({response:e.target.value as Change["response"]})}>
          {responses.map(p=><option key={p}>{p}</option>)}
        </select></label>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-3">
        {next>=0?<label className="flex items-center gap-2"><input type="checkbox" checked={draft.deny}
          onChange={e=>update({deny:e.target.checked,response:"Recorded"})}/>Deny step {next+1} · {events[next].label}</label>:<span>No remaining tool calls</span>}
        <button className="btn-primary" disabled={rows.length>=20} onClick={add}>{rows.length>=20?"20 branch limit":"Replay from step "+(draft.at+1)}</button>
      </div>
      <p className="text-xs text-fg-muted">Instructions are fixed simulation rules. Memory and response target the first tool from the checkpoint. Only “Use remembered receipts” reads memory. Refresh clears branches.</p>
    </div>
    <div className="card min-w-0 space-y-3 p-5">
      <h2 className="font-semibold">Compare timelines</h2>
      <div className="overflow-x-auto">
        <table className="w-full whitespace-nowrap text-left text-xs">
          <thead className="text-fg-muted"><tr><th className="py-2">Timeline</th>
            {events.map((e,i)=><th key={i} className="max-w-44 truncate px-2" title={e.label}>{i+1}. {e.label}</th>)}<th>Outcome</th></tr></thead>
          <tbody>{[baseline,...rows].map(({name,change},index)=>{
            const run=replay(events,change);
            const chosen=index===0?selected===-1||!rows.length:selected===index-1;
            return <tr key={name} className={"border-t border-line "+(chosen?"bg-signal/5":"")}>
              <th className="py-3 pr-3"><button aria-pressed={chosen} className="text-signal hover:underline"
                onClick={()=>{select(index-1);setDraft(change)}}>{name}</button></th>
              {run.steps.map((step,i)=><td key={i} className={"px-2 "+(index && i<change.at?"text-fg-faint":step.startsWith("Repeat")||step==="Error"?"text-fail":step==="Reused"?"text-ok":"text-fg-muted")}>
                {index>0 && i===change.at && <span className="mr-1 text-signal">↳</span>}{step}</td>)}
              <td className={run.outcome==="Completed"?"text-ok":"text-warn"}>{run.outcome}</td>
            </tr>;
          })}</tbody>
        </table>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line pt-4">
        <div aria-live="polite"><strong>{active.name} · {result.outcome}</strong>
          <p className="mt-1 text-xs text-fg-muted">{active.change.policy} · {result.calls} tool calls · {result.repeats} repeats</p></div>
        {canExport && <button className="btn-ghost" onClick={()=>download(regression(events,active.change))}>Export regression JSON</button>}
      </div>
      <p className="text-xs leading-relaxed text-fg-muted">Select a timeline to load its settings. Replay starts from the original. Matching agent, tool and exact recorded inputs count as the same operation. A repeat can be intentional. Completion describes the simulation and never verifies a production fix.</p>
    </div>
  </div>;
}
