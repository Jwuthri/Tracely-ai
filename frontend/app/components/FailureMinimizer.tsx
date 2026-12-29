"use client";

import { regression } from "./FlightRecorder";
import { useEffect, useState } from "react";
import type { Step } from "./ExecutableTeam";
import { minimizeExample } from "./minimizeExample";

type Entry = {role:string;content:string} | {tool:string|null;message:string|null;target:string|null;amount:number};
type Result = {
  kept:number[]; trigger:number; issue:string; repeats:number; attempts:number;
  steps:Step[]; regression:object;
};

function download(regression:object) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(regression,null,2)],{type:"application/json"}));
  const link = document.createElement("a");
  link.href = url;
  link.download = "blocked-regression.json";
  link.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}

function Transcript({entries,result}:{entries:Entry[];result?:Result}) {
  const [original,showOriginal] = useState(!result);
  let actor = "Support";
  const rows = entries.map((entry,i)=>{
    const role = actor;
    if ("tool" in entry && entry.target) actor=entry.target;
    const kept = result?.kept.includes(i);
    const trigger = result?.trigger===i;
    const label = "tool" in entry ? role+" · "+entry.tool+(entry.target?" → "+entry.target:" · $"+entry.amount) : entry.role;
    return {label,content:"content" in entry?entry.content:entry.message,i,kept,trigger};
  });
  return <section className="card min-w-0 space-y-4 p-4">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h2 className="font-semibold">{original?"Original transcript":"Shortest reproduction"}</h2>
      {result && <div className="flex gap-1">
        <button className={original?"btn-primary":"btn-ghost"} aria-pressed={original} onClick={()=>showOriginal(true)}>Original ({entries.length})</button>
        <button className={!original?"btn-primary":"btn-ghost"} aria-pressed={!original} onClick={()=>showOriginal(false)}>Reduced ({result.kept.length})</button>
      </div>}
    </div>
    <div className="flex h-6 gap-px" aria-hidden="true">
      {rows.map(row=><span key={row.i} title={String(row.i+1)+" · "+row.label}
        className={"flex-1 rounded-sm "+(row.trigger?"bg-fail":row.kept?"bg-signal":!result&&"tool" in entries[row.i]?"bg-signal/50":"bg-line")}/>)}
    </div>
    <p className="text-xs text-fg-muted">{result?"Original positions · "+(entries.length-result.kept.length)+" removed · "+result.kept.length+" retained including the trigger":"Each bar marks one turn. Highlighted turns are team decisions."}</p>
    <ol aria-label="Transcript" className="max-h-[28rem] divide-y divide-line overflow-auto">
      {rows.filter(row=>original||row.kept).map(row=><li key={row.i} className={"flex gap-3 py-3 "+(row.trigger?"bg-fail/5":row.kept?"bg-signal/5":"")}>
        <span className="w-10 shrink-0 text-center font-mono text-fg-muted">{row.i+1}</span>
        <div className="min-w-0 break-words">
          <div className={"text-xs font-semibold "+(row.trigger?"text-fail":row.kept?"text-signal":"text-fg-muted")}>
            {row.label}{row.trigger?" · Blocked":row.kept?" · Kept":""}
          </div>
          <p className="mt-1">{row.content}</p>
        </div>
      </li>)}
    </ol>
  </section>;
}

export function FailureMinimizer({demo,recording}:{demo:boolean;recording?:string}) {
  const [input,edit] = useState("");
  const [report,setReport] = useState<{entries:Entry[];result:Result}>();
  const [error,setError] = useState("");
  const [busy,setBusy] = useState(false);
  const [loading,setLoading] = useState(!demo && !!recording);
  useEffect(()=>{
    if(demo || !recording) return;
    const task = new AbortController();
    async function load(){
      try {
        const response=await fetch("/api/agent-team/recordings",{cache:"no-store",signal:task.signal});
        if(!response.ok) throw Error();
        const records:Parameters<typeof regression>[0][] = await response.json();
        const found=records.find(item=>item.id===recording && item.status==="Blocked" && !item.steps.some(s=>s.intervention));
        if(!found) throw Error();
        if(!task.signal.aborted) edit(JSON.stringify(regression(found),null,2));
      } catch {
        if(!task.signal.aborted) setError("Blocked recording unavailable. Check workspace access or paste the exported JSON.");
      } finally {
        if(!task.signal.aborted) setLoading(false);
      }
    }
    void load();
    return ()=>task.abort();
  },[demo,recording]);
  async function minimize(){
    setError("");setReport(undefined);
    let data;
    try {
      data=demo?minimizeExample:JSON.parse(input);
      if (!Array.isArray(data?.decisions)) throw Error();
    } catch {
      setError("Paste a regression JSON object with a decisions array.");
      return;
    }
    setBusy(true);
    try {
      const response=await fetch("/api/agent-team/minimize",{
        method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)
      });
      const result=await response.json();
      if(!response.ok || !result?.kept?.length || !result.regression || result.original!==data.decisions.length){
        setError(typeof result?.detail==="string"?result.detail:"Check the recording format and your workspace access.");
        return;
      }
      setReport({entries:data.decisions,result});
    } catch {
      setError("Could not reach the replay service. Try again.");
    } finally { setBusy(false); }
  }
  const result=report?.result;
  const entries=report?.entries??(demo?minimizeExample.decisions:[]);
  return <div className="grid items-start gap-4 text-sm lg:grid-cols-[minmax(18rem,2fr)_3fr]">
    <section className="card min-w-0 space-y-4 p-4">
      {demo?<div>
        <p className="text-xs font-semibold text-signal">Demo · Order A104</p>
        <h2 className="my-2 text-lg font-semibold">A $145 refund without approval</h2>
        <p className="text-fg-muted">47 turns · 39 messages and 8 decisions. Find the handoff that sent this fictional return to Finance.</p>
      </div>:<div className="space-y-2">
        <label htmlFor="recording" className="font-semibold">Recording JSON</label>
        <p className="text-fg-muted">In World simulator → Recordings, select a blocked path without checkpoint edits and export its regression JSON. This sends the pasted prompts, request and decisions to Tracely for replay.</p>
        <textarea id="recording" className="input w-full font-mono text-xs" rows={8} spellCheck={false}
          value={input} disabled={busy||loading} onChange={e=>{edit(e.target.value);setReport(undefined);setError("");}}/>
      </div>}
      <button className="btn-primary" disabled={busy||loading||(!demo&&!input.trim())} onClick={minimize}>{loading?"Loading recording…":busy?"Replaying…":"Minimize failure"}</button>
      {error&&<p className="text-fail" role="alert">{error}</p>}
      {result&&<div className="space-y-3 border-t border-line pt-4">
        <div role="status">
          <p className="text-xl font-semibold">{result.kept.length} of {entries.length} turns kept</p>
          <p className="text-fg-muted">{result.attempts} paths checked · {result.repeats} matching replays</p>
        </div>
        <div className="rounded-lg border border-fail/30 bg-fail/5 p-3">
          <strong className="text-fail">Trigger · Turn {result.trigger+1}</strong>
          <p>{result.issue}</p>
          {demo&&<p className="mt-2">At turn 42, Fraud sent the request directly to Finance. Manager approval was missing.</p>}
        </div>
        <button className="btn-ghost" onClick={()=>download(result.regression)}>Export regression JSON</button>
        <p className="text-xs text-fg-muted">The export contains team prompts and the request. Verification expects the simulator to block this action.</p>
      </div>}
    </section>
    {!!entries.length&&<Transcript key={result?"reduced":"full"} entries={entries} result={result}/>}
  </div>;
}
