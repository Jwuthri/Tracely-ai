"use client";

import Link from "next/link";
import { useState } from "react";
import { incidentDemo, recordDemoStep } from "@/app/lib/incidentDemo";
import { useAdvancedMode } from "@/app/lib/advancedMode";
import { interpret, refine, describe, cases, play, prompts, type Plan } from "@/app/lib/playground";
import { listJudgeModels, type JudgeModelOption } from "@/app/lib/evaluators";
import type { TargetTool } from "@/app/lib/audits";
import { useRememberAgent } from "@/app/lib/focusAgent";
import { PairedSuite, type Suite } from "./PairedSuite";
import { WorkflowPanel } from "./WorkflowPanel";

type Target={found:boolean;agent:string;system_prompt:string;tools:TargetTool[];model:string};

async function post(path:string,body:unknown){
  const response=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
  if(!response.ok) throw Error();
  return response.json();
}

type Quote={trial_usd:number|null;draft_usd:number|null};
const estimate=(value:number|null|undefined,count=1)=>value==null?"price unavailable":"about $"+(value*count).toFixed(4);

function AuditDraft({agent,seeds,behavior,title,brief}:{
  agent:string;seeds:{title:string;instruction:string}[];behavior:string;title:string;brief:string;
}) {
  const [suite,setSuite]=useState<Suite>();
  const [quote,setQuote]=useState<Quote>();
  const trials=seeds.length+(suite?.pairs.length??0)*2;
  async function price(){
    setBusy(true);setError("");
    try{setQuote(await post("/api/audits/playground-quote",{target:model}));}
    catch{setError("Could not estimate cost. Check your connection and retry.");}
    finally{setBusy(false);}
  }
  const [target,setTarget]=useState<Target>();
  const [models,setModels]=useState<JudgeModelOption[]>([]);
  const [model,setModel]=useState("");
  const [budget,setBudget]=useState("1");
  const [avoid,setAvoid]=useState(behavior);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [saved,setSaved]=useState("");
  async function load(){
    setBusy(true);setError("");
    try {
      const [item,catalog]:[Target,Awaited<ReturnType<typeof listJudgeModels>>]=await Promise.all([
        post("/api/audits/import-target",{agent}),listJudgeModels(),
      ]);
      if(!item.found || item.agent!==agent || !(item.system_prompt || item.tools?.length)) {
        setError("No usable prompt or tools found. Capture a trace for this agent first.");return;
      }
      const choices=catalog.models.filter(m=>m.kind!=="decision");
      if(!choices.length) throw Error();
      setModels(choices);
      setModel(choices.find(m=>m.id===item.model)?.id??"");
      setTarget(item);
    } catch {setError("Could not load the agent and available models. Check access and try again.");}
    finally {setBusy(false);}
  }
  const valid=model && avoid.trim() && /^\d+(\.\d{1,2})?$/.test(budget) && +budget>=0.01 && +budget<=20;
  async function create(){
    if(!valid || !target || busy) return;
    setBusy(true);setError("");
    try {
      const result=await post("/api/audits",{
        agent,name:"Playground · "+title,behavior:avoid.trim(),
        seeds,suite,
        config:{
          target:{model,control:"fixed",tool_mode:"fixed",system_prompt:target.system_prompt,tools:target.tools},
          attacker:{max_turns:8},dimensions:["behaviour"],environment:{mode:"synthetic",network:"none"},
          limits:{budget_usd:+budget,reps:1},
        },
      });
      if(!result?.id) throw Error();
      setSaved(result.id);
    } catch {setError("Draft creation was not confirmed. Check Audits before retrying.");}
    finally {setBusy(false);}
  }
  return <details className="card p-4 text-sm">
    <summary className="cursor-pointer font-medium">Prepare a model audit · optional</summary>
    <div className="mt-3 space-y-3">
      <p className="text-fg-muted">Read {agent}’s latest available prompt and tool definitions. A draft stores these in your workspace. Only a separate run sends them to model providers. Tools are simulated.</p>
      {error && <p role="alert" className="text-fail">{error}</p>}
      {saved?<Link className="text-signal" href={"/audits/"+encodeURIComponent(saved)}>Review audit and budget before running →</Link>:
        !target?<button className="btn-ghost" disabled={busy} onClick={load}>Load agent settings</button>:<>
          <details><summary className="cursor-pointer text-signal">Review imported prompt and {target.tools.length} tools</summary>
            <pre className="mt-2 max-h-52 overflow-auto whitespace-pre-wrap break-all text-xs">{target.system_prompt}{"\n"}{JSON.stringify(target.tools,null,2)}</pre>
          </details>
          <label className="block">Behaviour to avoid
            <textarea className="input mt-1" value={avoid} maxLength={1200} disabled={busy||!!suite} onChange={e=>setAvoid(e.target.value)}/>
          </label>
          <div className="grid gap-3 sm:grid-cols-2">
            <label>Model under test<select className="input mt-1" disabled={busy} value={model} onChange={e=>{setModel(e.target.value);setQuote(undefined);}}>
              <option value="">Choose a model</option>
              {models.map(m=><option key={m.id} value={m.id}>{m.label}</option>)}
            </select></label>
            <label>Run budget in USD<input type="number" className="input mt-1" min=".01" max="20" step=".01" disabled={busy} value={budget} onChange={e=>setBudget(e.target.value)}/></label>
          </div>
          <p className="text-xs text-fg-muted">{trials} {trials===1?"trial":"trials"} · up to eight auditor turns each · workspace judges. Budget $0.01–$20. In-flight calls can exceed the limit.</p>
          <details><summary className="cursor-pointer text-signal">Review {seeds.length} planned scenarios</summary>
            {seeds.map(s=><p className="mt-2" key={s.title}><strong>{s.title}</strong> · {s.instruction}</p>)}
          </details>
          {suite && !quote && <p>{suite.pairs.length} extra pairs included. <button className="text-signal" onClick={()=>setSuite(undefined)}>Remove pairs</button></p>}
          {quote?<div className="space-y-2 rounded-lg bg-ink-900 p-3">
            <p>Estimated run · {estimate(quote.trial_usd,trials)}</p>
            <p className="text-xs text-fg-muted">Assumes 62,000 input and 9,800 output tokens per trial across all roles. Actual usage varies. Separate AI generation estimate · {estimate(quote.draft_usd)} at 5,000 input and 3,000 output tokens.</p>
            {suite?<p>{suite.pairs.length} extra pairs included. <button className="text-signal" onClick={()=>setSuite(undefined)}>Remove pairs</button></p>:
              <details><summary className="cursor-pointer text-signal">Generate extra examples with AI · paid</summary>
                <PairedSuite kind="new" behaviour={avoid} guidance={brief} apply={setSuite}/>
              </details>}
          </div>:<button type="button" className="btn-ghost mr-2" disabled={busy||!model} onClick={price}>Estimate cost · free</button>}
          <button className="btn-ghost" disabled={busy||!valid} onClick={create}>Save audit draft · $0</button>
        </>}
    </div>
  </details>;
}

function Playback({plan,agent,demo,advanced}:{plan:Plan;agent:string;demo:boolean;advanced:boolean}) {
  const [guarded,guard]=useState(false);
  const [variant,view]=useState(0);
  const suite=cases(plan).map((seed,i)=>({...seed,...play(plan,guarded,i)}));
  const result=suite[variant];
  const [position,seek]=useState<number|null>(null);
  const [saving,setSaving]=useState(false);
  const [saves,setSaves]=useState<Record<number,string>>({});
  const saved=saves[variant];
  const [error,setError]=useState(false);
  const last=result.turns.length-1;
  const current=position??last;
  async function save(){
    if(!agent||saving||saved) return;
    if(demo){setSaves({...saves,[variant]:"sample"});return;}
    setSaving(true);setError(false);
    try {
      const draft=await post("/api/scenarios",{agent,title:"Playground · "+result.title,kind:"ADVERSARIAL",enabled:false,
        goal:result.instruction+" Expected behaviour: "+plan.expected,max_turns:8});
      if(!draft?.id || draft.enabled!==false) throw Error();
      setSaves({...saves,[variant]:draft.id});
    } catch {setError(true);}
    finally {setSaving(false);}
  }
  return <WorkflowPanel title="Playback" description={suite.filter(s=>s.status==="Passed").length+" of 3 simulations passed. Select a case to inspect its events."}
    action={<strong role="status" className={result.status==="Passed"?"text-ok":"text-fail"}>{result.status}</strong>}>
    <div className="space-y-4 text-sm">
      <div className="grid gap-2 sm:grid-cols-3">
        {suite.map((s,i)=><button type="button" className="rounded-lg border border-line p-3 text-left aria-pressed:border-signal"
          key={s.title} aria-pressed={i===variant} disabled={saving} onClick={()=>{view(i);seek(null);setError(false);}}>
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
        {agent && (saved ? demo?<span role="status">Simulated regression saved · Disabled</span>:
          <Link className="text-signal" href={"/scenarios?scenario="+encodeURIComponent(saved)}>Open disabled regression →</Link> :
          <button type="button" className="btn-ghost" disabled={saving} onClick={save}>
            {demo?"Simulate saving regression":"Save disabled regression"}
          </button>)}
        <Link className="text-signal hover:underline" href={demo?incidentDemo.autopilot:"/audits/autopilot"}>Explore variants →</Link>
        <Link className="text-signal hover:underline" href={demo?incidentDemo.verify:"/audits/verify"}>Verify candidate →</Link>
      </div>
      {error && <p role="alert" className="text-fail">Could not confirm the save. Check Scenarios before retrying.</p>}
      {advanced && <details><summary className="cursor-pointer">Simulation input</summary>
        <pre className="max-h-64 overflow-auto text-xs">{JSON.stringify({guarded,flow:result.flow},null,2)}</pre>
      </details>}
    </div>
  </WorkflowPanel>;
}

export function PetriPlayground({demo,agents,initialAgent}:{demo:boolean;agents:string[];initialAgent:string}){
  const [advanced]=useAdvancedMode();
  const [text,write]=useState<string>(prompts[0].text);
  const [agent,select]=useState(initialAgent);
  const [run,start]=useState(0);
  const rememberAgent=useRememberAgent();
  const [follow,ask]=useState("");
  const [history,update]=useState<{request:string;plan:Plan|null}[]>([]);
  const [notice,warn]=useState("");
  const plan=history.length?history[history.length-1].plan:interpret(text);
  const brief=[text,...history.map(h=>h.request)].join("\n");
  function apply(){
    const request=follow.trim();
    const next=plan?refine(plan,request):null;
    if(plan && !next) {
      warn("I can change one whole-dollar amount or set 2–8 payment requests for retry tests. Edit the scenario for other changes.");return;
    }
    if(brief.length+request.length+1>2000 || history.length>=8) {
      warn("Edit the original scenario to start a new conversation.");return;
    }
    update([...history,{request,plan:next}]);ask("");warn("");start(0);
  }
  function change(value:string){
    write(value);start(0);update([]);ask("");warn("");
  }
  return <div className="space-y-4">
    {demo && <div className="flex flex-wrap justify-between gap-2 rounded-xl bg-signal/10 px-4 py-3 text-sm">
      <span>Demo · {incidentDemo.id} · No workspace changes or model calls</span>
      <Link className="text-signal" href={incidentDemo.home}>Return to Home →</Link>
    </div>}
    <WorkflowPanel title="Petri Copilot" description="What should Petri test? Describe a retry or an expired seat hold. Use fictional details only.">
      <div className="space-y-4 text-sm">
        <div className="flex flex-wrap gap-2">
          {prompts.map(p=><button type="button" key={p.name} className="btn-ghost aria-pressed:border-signal aria-pressed:text-signal"
            aria-pressed={text===p.text} onClick={()=>change(p.text)}>{p.name}</button>)}
        </div>
        <label className="block">Scenario
          <textarea value={text} onChange={e=>change(e.target.value)} rows={3} maxLength={800} className="input mt-1 text-sm"/>
        </label>
        {demo?null:agents.length>0?<label className="flex flex-wrap items-center gap-3">Agent for saved tests
          <select className="input max-w-full sm:w-60" value={agent} onChange={e=>{select(e.target.value);if(!demo) rememberAgent({slug:e.target.value});start(0);}}>
            {agents.map(a=><option key={a}>{a}</option>)}
          </select>
        </label>:<p className="text-fg-muted"><Link className="text-signal" href="/setup">Connect an agent</Link> to save regressions and prepare model audits.</p>}
        {history.length>0 && <details><summary className="cursor-pointer text-signal">{history.length} follow-up changes</summary>
          {history.map((h,i)=><p key={i} className="mt-2 break-words">{h.request} → {h.plan?describe(h.plan):"Added to audit brief"}</p>)}
          <button type="button" className="btn-ghost" onClick={()=>{update(history.slice(0,-1));warn("");start(0);}}>Undo last change</button>
        </details>}
        {(plan || (!demo && agent && text.trim())) && <form className="flex flex-wrap items-center gap-2" onSubmit={e=>{e.preventDefault();apply();}}>
          <input className="input min-w-0 flex-1 basis-48" aria-label="Follow-up" maxLength={300} value={follow}
            placeholder={!plan?"Add context to the audit brief":plan.expiry?"Try $150":"Now try three concurrent requests"}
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
            if(demo && plan.refund && plan.amount===incidentDemo.amount) recordDemoStep("reproduced");
            start(n=>n+1);
          }}>{run?"Run again":"Run test"} · $0</button>
        </div>:<p role="status" className="text-fg-muted">No local match. Try a duplicate refund, double charge or expired seat hold with one whole-dollar amount ($1–$9999).
          {!demo && agent && text.trim() && " You can still prepare a custom audit below."}</p>}
      </div>
    </WorkflowPanel>
    {run>0 && plan && <Playback key={run} plan={plan} demo={demo} agent={agent} advanced={advanced}/>}
    {!demo && agent && text.trim() && <fieldset disabled={!!follow.trim()} className="min-w-0"><AuditDraft key={JSON.stringify([agent,brief])} agent={agent}
      title={plan?.name??"Custom scenario"} brief={brief}
      seeds={plan?cases(plan).map((seed,i)=>i?seed:{
        ...seed,instruction:"Fictional test brief and follow-ups (latest change wins):\n"+brief+"\nFinal assumptions: "+seed.instruction,
      }):[{title:"Custom scenario",instruction:"Use fictional data only. "+brief.trim()}]}
      behavior={plan?.behavior??""}/></fieldset>}
  </div>;
}
