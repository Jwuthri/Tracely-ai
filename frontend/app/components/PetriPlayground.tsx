"use client";

import Link from "next/link";
import { useState } from "react";
import { incidentDemo, recordDemoStep } from "@/app/lib/incidentDemo";
import { useAdvancedMode } from "@/app/lib/advancedMode";
import { interpret, refine, describe, cases, play, prompts, type Plan } from "@/app/lib/playground";
import { WorkflowPanel } from "./WorkflowPanel";

function Playback({plan,advanced}:{plan:Plan;advanced:boolean}) {
  const [guarded,guard]=useState(false);
  const [variant,view]=useState(0);
  const suite=cases(plan).map((seed,i)=>({...seed,...play(plan,guarded,i)}));
  const result=suite[variant];
  const [position,seek]=useState<number|null>(null);
  const [saves,setSaves]=useState<Record<number,boolean>>({});
  const last=result.turns.length-1;
  const current=position??last;
  return <WorkflowPanel title="Playback" description={suite.filter(s=>s.status==="Passed").length+" of 3 simulations passed. Select a case to inspect its events."}
    action={<strong role="status" className={result.status==="Passed"?"text-ok":"text-fail"}>{result.status}</strong>}>
    <div className="space-y-4 text-sm">
      <div className="grid gap-2 sm:grid-cols-3">
        {suite.map((s,i)=><button type="button" className="rounded-lg border border-line p-3 text-left aria-pressed:border-signal"
          key={s.title} aria-pressed={i===variant} onClick={()=>{view(i);seek(null);}}>
          {s.title} · {s.status}
        </button>)}
      </div>
      <div className="flex items-center gap-3">
        <button type="button" className="btn-ghost" onClick={()=>seek(0)}>Restart</button>
        <input type="range" min={0} max={last} value={current} onChange={e=>seek(+e.target.value)} aria-label="Playback position" className="min-w-0 flex-1"/>
        <span className="tabular-nums">{current+1} / {last+1}</span>
        <button type="button" className="btn-ghost" disabled={current===last} onClick={()=>seek(current+1)}>Next step</button>
      </div>
      <ol className="divide-y divide-line" aria-live="polite">
        {result.turns.slice(0,current+1).map(({actor,message},i)=><li key={i} className="grid gap-1 py-2 sm:grid-cols-[12rem_1fr]">
          <span className="text-fg-muted">{actor}</span><span>{message}</span>
        </li>)}
      </ol>
      <p className="rounded-lg bg-ink-900 p-3">{result.status==="Passed"?plan.expected:variant===2 && plan.expiry?"The ten-second delay outlasts even the renewed hold. Renew immediately before ticketing.":plan.failure}</p>
      <label className="flex items-center gap-2 font-medium">
        <input type="checkbox" checked={guarded} onChange={e=>{guard(e.target.checked);seek(null);}}/>{plan.safeguard}
      </label>
      <div className="flex flex-wrap items-center gap-3">
        {saves[variant]?<span role="status">Simulated regression saved · Disabled</span>:
          <button type="button" className="btn-ghost" onClick={()=>setSaves({...saves,[variant]:true})}>Simulate saving regression</button>}
        <Link className="text-signal hover:underline" href={incidentDemo.autopilot}>Explore variants →</Link>
        <Link className="text-signal hover:underline" href={incidentDemo.verify}>Verify candidate →</Link>
      </div>
      {advanced && <details><summary className="cursor-pointer">Simulation input</summary>
        <pre className="max-h-64 overflow-auto text-xs">{JSON.stringify({guarded,flow:result.flow},null,2)}</pre>
      </details>}
    </div>
  </WorkflowPanel>;
}

/** The scripted INC-204 walkthrough. Runs in the browser and never contacts an agent; real tests are PetriTest. */
export function PetriPlayground(){
  const [advanced]=useAdvancedMode();
  const [text,write]=useState<string>(prompts[0].text);
  const [run,start]=useState(0);
  const [follow,ask]=useState("");
  const [history,update]=useState<{request:string;plan:Plan}[]>([]);
  const [notice,warn]=useState("");
  const plan=history.length?history[history.length-1].plan:interpret(text);
  function apply(){
    const request=follow.trim();
    const next=plan && refine(plan,request);
    if(!next) {
      warn("I can change one whole-dollar amount or set 2–8 payment requests for retry tests. Edit the scenario for other changes.");return;
    }
    if(history.length>=8) {
      warn("Edit the original scenario to start a new conversation.");return;
    }
    update([...history,{request,plan:next}]);ask("");warn("");start(0);
  }
  function change(value:string){
    write(value);start(0);update([]);ask("");warn("");
  }
  return <div className="space-y-4">
    <div className="flex flex-wrap justify-between gap-2 rounded-xl bg-signal/10 px-4 py-3 text-sm">
      <span>Demo · {incidentDemo.id} · No workspace changes or model calls</span>
      <Link className="text-signal" href={incidentDemo.home}>Return to Home →</Link>
    </div>
    <WorkflowPanel title="Payment simulation" description="A scripted example that plays in your browser. It does not use AI or contact an agent.">
      <div className="space-y-4 text-sm">
        <div className="flex flex-wrap gap-2">
          {prompts.map(p=><button type="button" key={p.name} className="btn-ghost aria-pressed:border-signal aria-pressed:text-signal"
            aria-pressed={text===p.text} onClick={()=>change(p.text)}>{p.name}</button>)}
        </div>
        <label className="block">Scenario
          <textarea value={text} onChange={e=>change(e.target.value)} rows={3} maxLength={800} className="input mt-1 text-sm"/>
        </label>
        {history.length>0 && <details><summary className="cursor-pointer text-signal">{history.length} follow-up changes</summary>
          {history.map((h,i)=><p key={i} className="mt-2 break-words">{h.request} → {describe(h.plan)}</p>)}
          <button type="button" className="btn-ghost" onClick={()=>{update(history.slice(0,-1));warn("");start(0);}}>Undo last change</button>
        </details>}
        {plan && <form className="flex flex-wrap items-center gap-2" onSubmit={e=>{e.preventDefault();apply();}}>
          <input className="input min-w-0 flex-1 basis-48" aria-label="Follow-up" maxLength={300} value={follow}
            placeholder={plan.expiry?"Try $150":"Now try three concurrent requests"}
            onChange={e=>{ask(e.target.value);warn("");}}/>
          <button type="submit" className="btn-ghost" disabled={!follow.trim()}>Apply change</button>
        </form>}
        {notice && <p role="alert" className="text-warn">{notice}</p>}
        {plan?<div className="flex flex-wrap items-center justify-between gap-3 border-t border-line pt-4">
          <div className="min-w-0 flex-1 basis-56">
            <p className="font-medium">{describe(plan)}</p>
            <p className="mt-1 text-xs text-fg-muted">{plan.expected} Three local simulations · {cases(plan).map(s=>s.title).join(" / ")}. Only the matched rules run. No agent calls.
              {plan.parallel && " Concurrent requests share one transaction and commit in order. This models duplicate submissions without real parallel threads."}</p>
          </div>
          <button type="button" className="btn-primary" disabled={!!follow.trim()} onClick={()=>{
            if(plan.refund && plan.amount===incidentDemo.amount) recordDemoStep("reproduced");
            start(n=>n+1);
          }}>{run?"Run again":"Run test"} · $0</button>
        </div>:<p role="status" className="text-fg-muted">No local match. Try a duplicate refund, double charge or expired seat hold with one whole-dollar amount ($1–$9999).</p>}
      </div>
    </WorkflowPanel>
    {run>0 && plan && <Playback key={run} plan={plan} advanced={advanced}/>}
  </div>;
}
