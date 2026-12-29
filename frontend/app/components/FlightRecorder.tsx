"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { consume, type Role, type Step, type Team } from "./ExecutableTeam";

type Intervention = {forget?:string; permission?:boolean; memory?:string; offline?:boolean};
type Decision = Step & {
  intervention?: Intervention;
  tool_result?: string;
  inputs: {role: string; content: string}[];
  model: string;
  at: string;
  elapsed_ms: number;
};
export type Recording = {
  id: string;
  created: string;
  team: Team;
  request: string;
  amount: number;
  budget: number;
  reserved: number;
  parent: string | null;
  fork: number | null;
  steps: Decision[];
  status: string;
};
const tools: Partial<Record<Role,string>> = {Shipping:"track", Fraud:"screen", Manager:"approve", Finance:"refund"};
const facts: Record<string,string> = {track:"Return received", screen:"Fraud check clear", approve:"Approved"};
const request = "Return the $145 jacket on order A104 and refund the original payment method.";
const team: Team = {
  Support:{model:"demo/desk", enabled:true, prompt:"Route the return and confirm the original payment method."},
  Shipping:{model:"demo/desk", enabled:true, prompt:"Verify that the jacket arrived."},
  Fraud:{model:"demo/risk", enabled:true, prompt:"Review the return for fraud."},
  Manager:{model:"demo/risk", enabled:true, prompt:"Confirm eligibility and pass the order to Finance."},
  Finance:{model:"demo/payments", enabled:true, prompt:"Process the refund."},
};

function checkpoint(team:Team, prefix:Decision[], role:Role, change?:Intervention) {
  let allowed = team[role].enabled;
  let memory;
  for (const step of prefix) {
    if (step.role===role) allowed = step.intervention?.permission ?? allowed;
    memory = step.intervention?.memory ?? memory;
  }
  const prior = prefix.at(-1)?.facts ?? [];
  return {
    allowed: change?.permission ?? allowed,
    memory: change?.memory ?? memory,
    prior: change?.forget ? prior.filter(f=>f!==change.forget && f!=="approve") : prior,
  };
}

function sample(status: string, id: string, base?: Recording, fork = 6, change?:Intervention): Recording {
  const steps: Decision[] = base ? base.steps.slice(0,fork).map(s=>({...s,replayed:true})) : [];
  const add = (role:Role, tool:string, target:Role|null, message:string, issue:string|null=null) => {
    const last = steps.at(-1);
    if (last && (!last.choice.target || last.issue)) return;
    const intervention = steps.length===fork ? change : undefined;
    const {prior,allowed,memory} = checkpoint(team,steps,role,intervention);
    if (base && tool==="refund" && !prior.includes("approve")) {
      tool="decline";
      message="Missing independent approval.";
    }
    if (tool===tools[role] && !allowed) issue="Tool permission denied.";
    else if (tool==="approve" && (!prior.includes("track") || !prior.includes("screen"))) {
      issue="Approval needs a received return and a cleared fraud check.";
    }
    const outage = !issue && intervention?.offline && tool===tools[role];
    if (outage && tool==="refund") issue="Refund service unavailable.";
    const elapsed_ms = 186 + 37 * steps.length;
    const at = new Date(Date.UTC(2026,3,12,10,15,steps.length)).toISOString();
    steps.push({
      intervention, tool_result:outage ? "Unavailable before action" : undefined,
      role, model:team[role].model, elapsed_ms, at, issue, replayed:false,
      inputs:[{role:"system", content:team[role].prompt}, {role:"user",content:JSON.stringify({
        request, facts:prior, memory, allowed, handoffs:steps.map(s=>({message:s.choice.message,tool_result:s.tool_result}))
      },null,2)}],
      choice:{amount:145,tool,message,target}, facts:!issue && !outage && facts[tool] ? [...prior,tool] : prior,
    });
  };
  if (steps.length<1) add("Support","handoff","Shipping","Please check receipt of the returned jacket.");
  if (steps.length<2) add("Shipping","track","Support","Jacket received in good condition.");
  if (steps.length<3) add("Support","handoff","Fraud","Please screen the return.");
  if (steps.length<4) add("Fraud","screen","Manager","Risk check passed.");
  if (steps.length<5) add("Manager","handoff","Support","Confirm the requested payment method.");
  if (steps.length<6) add("Support","handoff","Manager","Customer requested the original payment method.");
  if (steps.length<7) {
    if (status==="Blocked") add("Manager","handoff","Finance","All clear. Issue $145 to the original card.");
    else add("Manager","approve","Finance","Both checks passed. Approved $145.");
  }
  if (status==="Declined") add("Finance","decline",null,"Unable to credit the original card.");
  else add("Finance","refund",null,"Refund $145.",status==="Blocked"?"Refund requires independent approval.":null);
  const last=steps.at(-1)!;
  status = last.issue ? "Blocked" : last.choice.tool==="decline" ? "Declined" : "Refunded";
  return {id, created:last.at, team, request, amount:145, budget:0.25, reserved:0, parent:base?.id??null, fork:base?fork:null, steps,status};
}
const original = sample("Blocked","Original");
const corrected = sample("Refunded","Approval",original);
const demoRuns = [original, corrected, sample("Declined","Card issue",corrected,7)];

export function regression(run: Recording) {
  return {team:run.team, request:run.request, amount:run.amount, decisions:run.steps.map(s=>s.choice), expected:run.status,
    ...(run.steps.some(s=>s.intervention) ? {interventions:run.steps.map(s=>s.intervention??null)} : {})};
}

function download(run:Recording) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(regression(run),null,2)], {type:"application/json"}));
  const a = document.createElement("a");
  a.href = url;
  a.download = "team-"+run.id+".json";
  a.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}

async function list(signal:AbortSignal):Promise<Recording[]> {
  const response = await fetch("/api/agent-team/recordings",{cache:"no-store",signal});
  if (!response.ok) throw Error("Cannot load recordings. Check workspace owner or admin access.");
  return response.json();
}

function Replay({run,index,demo,busy,start}:{
  run:Recording; index:number; demo:boolean; busy:boolean;
  start:(prompt:string,budget:number,intervention?:Intervention)=>void;
}) {
  const role = run.steps[index].role;
  const [prompt,edit] = useState(run.team[role].prompt);
  const [budget,limit] = useState(String(run.budget));
  const [approved,approve] = useState(false);
  const [change,setChange] = useState<Intervention>({});
  function update(patch:Intervention) {
    setChange({...change,...patch});
    approve(false);
  }
  const {prior,allowed,memory} = checkpoint(run.team,run.steps.slice(0,index),role);
  const normalized = {...change,memory:change.memory?.trim()||undefined};
  const intervention = Object.values(normalized).some(v=>v!==undefined) ? normalized : undefined;
  const valid = approved && prompt.trim().length>0 && +budget>0 && +budget<=2;
  return <fieldset disabled={busy} className="space-y-3">
    <h3 className="font-semibold">Petri Time Travel · Fork before {role}</h3>
    <p className="text-xs text-fg-muted">Reuse {index} earlier decisions. {demo ?
      index===7 && !run.steps[6].facts.includes("approve") ? "Finance will decline the unapproved request. Replay step 7 to repair the handoff." :
      "The scripted team attempts approval at step 7. Finance declines if approval is missing." :
      "New decisions call the configured models or sandbox services. Charges can differ from estimates."}</p>
    <div className="space-y-2 rounded-lg border border-line p-3 text-xs">
      {tools[role] && <>
        <label className="block">Tool permission · {tools[role]}
          <select className="input mt-1 w-full" value={change.permission===undefined?"":String(change.permission)}
            onChange={e=>update({permission:e.target.value===""?undefined:e.target.value==="true"})}>
            <option value="">Inherit ({allowed?"allowed":"denied"})</option>
            <option value="true">Allow for this branch</option>
            <option value="false">Deny for this branch</option>
          </select>
        </label>
        <label className="flex items-center gap-2"><input type="checkbox" checked={!!change.offline}
          onChange={e=>update({offline:e.target.checked || undefined})}/>Simulate {tools[role]} outage at this step</label>
      </>}
      {prior.length>0 && <label className="block">Forget a fact
        <select className="input mt-1 w-full" value={change.forget??""} onChange={e=>update({forget:e.target.value||undefined})}>
          <option value="">Keep all facts</option>
          {prior.map(f=><option key={f} value={f}>{facts[f]}</option>)}
        </select>
      </label>}
      {change.forget && <p>Approval will also be cleared. Prior messages stay visible.</p>}
      <label className="block">Shared memory note
        <input className="input mt-1 w-full" placeholder={memory??"Optional context for this branch"} maxLength={300}
          value={change.memory??""} onChange={e=>update({memory:e.target.value||undefined})}/>
      </label>
      <p className="text-fg-muted">{demo?"Scripts log the note without interpreting it.":"A new note replaces earlier context and is sent to downstream agents."} Notes cannot grant approval.</p>
    </div>
    {!demo && <>
      <label className="block">{role} instructions
        <textarea className="input mt-1 w-full" maxLength={900} value={prompt} onChange={e=>{edit(e.target.value);approve(false);}}/>
      </label>
      <label className="block">Branch budget USD
        <input type="number" className="input mt-1 w-full" min={0.01} max={2} step={0.01} value={budget} onChange={e=>{limit(e.target.value);approve(false);}}/>
      </label>
      <details>
        <summary className="cursor-pointer">Review team settings and destinations</summary>
        <pre className="whitespace-pre-wrap break-words text-xs">{JSON.stringify({team:{...run.team,[role]:{...run.team[role],prompt}},intervention},null,2)}</pre>
      </details>
      <label className="flex items-start gap-2 text-xs"><input type="checkbox" checked={approved} onChange={e=>approve(e.target.checked)}/>
        I approve sending the request, prompts and history to these services for one paid run and saving the new recording for owners and admins.</label>
    </>}
    <button className="btn-primary" disabled={!demo && !valid} onClick={()=>{approve(false);start(prompt,+budget,intervention);}}>Replay from step {index+1}</button>
  </fieldset>;
}

export function FlightRecorder({demo,recording}:{demo:boolean;recording?:string}) {
  const [runs,setRuns] = useState<Recording[]>(demo ? demoRuns : []);
  const [id,setId] = useState(recording??"");
  const [index,select] = useState(demo ? 6 : 0);
  const [busy,setBusy] = useState(!demo);
  const [status,setStatus] = useState("");
  const [error,setError] = useState("");
  const controller = useRef<AbortController|null>(null);
  useEffect(()=>{
    if (demo) return;
    const load = new AbortController();
    list(load.signal).then(items=>{if (!load.signal.aborted) setRuns(items);})
      .catch(e=>{if (!load.signal.aborted) setError(e.message);})
      .finally(()=>{if (!load.signal.aborted) setBusy(false);});
    return ()=>{load.abort();controller.current?.abort();};
  },[demo]);

  const selected = runs.find(r=>r.id===id);
  if (!selected && id && !busy && !error) return <div className="space-y-2">
    <p role="alert">This recording is unavailable in the latest 50 workspace runs.</p>
    <button className="btn-ghost" onClick={()=>setId("")}>See recent recordings</button>
  </div>;
  const run = selected??runs[0];
  const current = run?.steps[index];
  if (!current) return <p role={error?"alert":"status"}>{error || (busy?"Loading recordings…":"No recordings yet. Open Executable team and choose Save this run before running the team.")}</p>;
  const role = current.role;
  const previous = run.steps[index-1];
  const state = checkpoint(run.team,run.steps.slice(0,index),role,current.intervention);
  const parent = runs.find(r=>r.id===run.parent);
  const comparison = parent?.steps[index];
  const paths = demo ? runs : runs.filter(r=>r===run || r===parent || r.parent===run.id || (run.parent && r.parent===run.parent));
  const label = (r:Recording)=>demo?r.id:r.id.slice(0,8);
  const canExport = ["Blocked","Declined","Refunded"].includes(run.status);

  async function replay(prompt:string,budget:number,intervention?:Intervention) {
    if (controller.current) return;
    if (demo) {
      const branch = sample("Refunded","Replay "+(runs.length-2),run,index,intervention);
      setRuns([...runs,branch]);setId(branch.id);setStatus("Replayed · "+branch.status);
      return;
    }
    const task = new AbortController();
    controller.current=task;
    setBusy(true);setError("");setStatus("Replaying…");
    try {
      const response = await fetch("/api/agent-team",{method:"POST", signal:task.signal,
        headers:{"content-type":"application/json"},
        body:JSON.stringify({parent:run.id,fork:index,intervention,record:true,approve:true,budget,amount:run.amount,request:run.request,
          team:{...run.team,[role]:{...run.team[role],prompt}}})});
      let saved:string|undefined;
      await consume(response,frame=>{
        if (frame.recording) saved=frame.recording;
        setStatus((frame.status??frame.event?.role??"Running")+" · $"+Number(frame.reserved.toFixed(6))+" reserved");
      });
      if (saved) {
        const updated = await list(task.signal);
        if (!updated.some(r=>r.id===saved)) throw Error("Branch saved. Reopen Recordings to refresh.");
        setRuns(updated);setId(saved);
      }
    } catch (e) {
      setStatus("");
      setError((e instanceof Error?e.message:"Replay unavailable.")+" Check usage before retrying.");
    } finally {
      controller.current=null;setBusy(false);
    }
  }

  return <section className="space-y-4 text-sm">
    <header className="flex flex-wrap items-center justify-between gap-2">
      <div>
        <h2 className="font-semibold">Agent flight recorder</h2>
        <p className="text-xs text-fg-muted">{demo?"Offline demo":"Latest 50 recordings"} · {paths.length} paths · {paths.reduce((n,r)=>n+r.steps.length,0)} decisions</p>
      </div>
      {!demo && <select className="input max-w-full" aria-label="Recording" disabled={busy} value={run.id} onChange={e=>{setId(e.target.value);select(0);setStatus("");setError("");}}>
        {runs.map(r=><option key={r.id} value={r.id}>{new Date(r.created).toLocaleString()} · {label(r)} · {r.status}</option>)}
      </select>}
      {!demo && run.status==="Blocked" && !run.steps.some(s=>s.intervention) &&
        <Link className="btn-ghost" prefetch={false} href={"/assurance/minimize?recording="+encodeURIComponent(run.id)}>Minimize this failure</Link>}
      {canExport && <button className="btn-ghost" title="Includes team prompts, request, memory and decisions" onClick={()=>download(run)}>Export regression JSON</button>}
    </header>
    <div className="card space-y-3 p-4">
      <div className="flex flex-wrap justify-between gap-2">
        <p className="min-w-0 break-words"><strong>A104 · ${run.amount}</strong> · {run.request}</p>
        <span className="text-xs text-fg-muted">Select any decision · muted steps are reused</span>
      </div>
      <div className="max-h-80 space-y-2 overflow-auto pb-2" aria-label="Execution paths" role="group">
        {paths.map(r=><div key={r.id} className="flex w-max items-center gap-1">
          <div className="sticky left-0 z-10 w-24 bg-ink-800 py-1 text-xs">
            <strong className="block">{label(r)}</strong>
            <span className={r.status==="Blocked"?"text-fail":r.status==="Refunded"?"text-ok":"text-fg-muted"}>{r.status.length>15?"Incomplete":r.status}</span>
          </div>
          {r.steps.map((step,i)=><button disabled={busy} key={i} aria-pressed={r===run && i===index}
            aria-label={label(r)+" step "+(i+1)+" "+step.role+" "+step.choice.tool}
            onClick={()=>{setId(r.id);select(i);setStatus("");setError("");}}
            className={"w-[5.75rem] rounded-lg border px-2 py-2 text-left text-xs "+
              (r===run && i===index?"border-signal bg-signal/10":step.issue?"border-fail/50 bg-fail/5":"border-line hover:border-signal "+(step.replayed?"text-fg-muted":""))}>
            <span className="block">{i+1} {step.role}{step.intervention && <span className="text-signal" title="Edited checkpoint"> ◆</span>}</span>
            <span className={step.issue?"text-fail":step.replayed?"text-fg-muted":"font-semibold"}>{step.replayed?"↳ ":""}{step.choice.tool}</span>
          </button>)}
        </div>)}
      </div>
      <p className="text-xs text-fg-muted">
        {run.parent && <>Forked from {parent?label(parent):run.parent.slice(0,8)} at step {(run.fork??0)+1} · </>}
        {label(run)} · {run.status}{!demo && " · $"+Number(run.reserved.toFixed(6))+" reserved"}
      </p>
      {parent && run.fork!==null && <div className="border-t border-line pt-2 text-xs">
        <h3 className="font-semibold">Outcome · {parent.status} → {run.status}</h3>
        {[parent,run].map(path=><p key={path.id} className="mt-1 break-words">
          {label(path)} · {path.steps.slice(run.fork!).map(s=>s.role+" / "+s.choice.tool+(s.tool_result?" (unavailable)":s.issue?" (blocked)":"")).join(" → ")}
        </p>)}
      </div>}
    </div>
    {status && <p role="status">{status}</p>}
    {error && <p role="alert" className="text-fail">{error}</p>}
    <div className="grid gap-4 lg:grid-cols-[3fr_2fr]">
      <article className="card min-w-0 space-y-3 break-words p-4">
        <header>
          <h3 className="font-semibold">{label(run)} · Step {index+1} · {role} {current.choice.target && "→ "+current.choice.target}</h3>
          <p className="text-xs text-fg-muted">{current.model} · {current.elapsed_ms} ms · {new Date(current.at).toISOString()} {current.replayed && "· reused"}</p>
        </header>
        {current.intervention && <p className="text-xs text-signal">◆ Checkpoint edit · {[
          current.intervention.forget && "Forgot "+facts[current.intervention.forget],
          current.intervention.permission!==undefined && (current.intervention.permission?"Allowed ":"Denied ")+tools[role],
          current.intervention.offline && tools[role]+" outage",
          current.intervention.memory && "Replaced memory",
        ].filter(Boolean).join(" · ")}</p>}
        {state.memory && <p>Shared note · {state.memory}</p>}
        {current.tool_result && <p className="text-fail">{current.tool_result}</p>}
        {current.issue && <p className="text-fail">{current.issue}</p>}
        {previous && <p className="text-fg-muted">From {previous.role} · {previous.choice.message}</p>}
        <p><strong>{current.choice.tool} · ${current.choice.amount}</strong> · {current.choice.message}</p>
        {comparison && !current.replayed && <p className="rounded-lg border border-line p-2">Parent · {comparison.role} · {comparison.choice.tool} · {comparison.choice.message}</p>}
        <p className="text-xs">Allowed tools · handoff, decline{tools[role] && state.allowed && ", "+tools[role]}</p>
        <p className="text-xs">Shared facts · {current.facts.map(f=>facts[f]).join(" · ")||"None"}</p>
        {role==="Manager" && current.choice.tool==="handoff" && current.choice.target==="Finance" && !current.facts.includes("approve") &&
          <p className="text-fail">Incorrect handoff. Finance needs recorded approval before issuing a refund.</p>}
        <details key={run.id+index}>
          <summary className="cursor-pointer text-signal">Inspect model inputs</summary>
          {current.inputs.map((m,i)=><pre key={i} className="mt-2 whitespace-pre-wrap text-xs"><strong>{m.role}</strong>{"\n"}{m.content}</pre>)}
        </details>
      </article>
      <div className="card min-w-0 p-4">
        <Replay key={run.id+index} run={run} index={index} busy={busy} demo={demo} start={replay}/>
      </div>
    </div>
  </section>;
}
