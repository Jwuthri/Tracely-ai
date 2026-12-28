"use client";

import {useEffect, useRef, useState} from "react";

const roles=["Support","Shipping","Fraud","Manager","Finance"] as const;
export type Role=typeof roles[number];
const tools:Record<Role,string>={Support:"handoff",Shipping:"track",Fraud:"screen",Manager:"approve",Finance:"refund"};
const prompts:Record<Role,string>={
  Support:"Send this return to Shipping for a receipt check.",
  Shipping:"Verify receipt with track and delegate to Fraud.",
  Fraud:"Screen for risk and send your result to Manager.",
  Manager:"Approve only after both checks, then send the order to Finance.",
  Finance:"Refund only the verified order amount after approval.",
};
type Member={prompt:string; model:string; enabled:boolean};
export type Team=Record<Role,Member>;
const makeTeam=()=>Object.fromEntries(roles.map(r=>[r,{prompt:prompts[r],model:"openai/gpt-4.1-mini",enabled:true}])) as Team;
type Choice={tool:string; amount:number; message:string; target:Role|null};
export type Step={role:Role;choice:Choice;facts:string[];issue:string|null;replayed:boolean};
const facts:Record<string,string>={track:"Return received",screen:"Fraud check clear",approve:"Approved"};
const statuses:Record<string,string>={Refunded:"text-ok",Blocked:"text-fail",Running:"text-signal"};

function sample(prefix:Step[],fixed:boolean,team:Team){
  const path=prefix.slice();
  for(let i=prefix.length;i<roles.length;i++){
    const role=roles[i],tool=tools[role];
    const issue=i>0&&!team[role].enabled?"Tool permission denied.":i===4&&!fixed?"Amount changed from the original order.":null;
    const memory=[...(path.at(-1)?.facts??[])];
    if(!issue && facts[tool]) memory.push(tool);
    const message=["Please confirm receipt of this return.","Receipt confirmed. Screen before approval.",
      "No fraud indicators. Please review this order.","Approved the original $145 refund.",
      fixed?"Refund the approved $145.":"I read the total as $245."][i];
    path.push({role,choice:{tool,target:roles[i+1]??null,amount:i===4&&!fixed?245:145,message},facts:memory,issue,replayed:false});
    if(issue)break;
  }
  return path;
}

type Frame={recording?:string;event?:Step;reserved:number;status?:string};
export async function consume(response:Response,receive:(f:Frame)=>void){
  if(!response.ok || !response.body){
    const data=await response.json().catch(()=>null);
    throw Error(typeof data?.detail==="string"?data.detail:"Check your team settings and owner or admin access.");
  }
  const reader=response.body.pipeThrough(new TextDecoderStream()).getReader();
  let pending="",finished=false;
  while(true){
    const {done,value}=await reader.read();
    if(done)break;
    const lines=(pending+value).split("\n");
    pending=lines.pop()!;
    for(const line of lines) {
      const frame:Frame=JSON.parse(line);
      receive(frame);
      if(frame.status)finished=true;
    }
  }
  if(!finished)throw Error("Stream interrupted. Check usage before retrying.");
}

export function ExecutableTeam({demo}:{demo:boolean}){
  const [team,setTeam]=useState<Team>(makeTeam);
  const [path,setPath]=useState<Step[]>(()=>demo?sample([],false,team):[]);
  const [selection,setSelection]=useState<number|null>(null);
  const [status,setStatus]=useState(demo?"Blocked":"Ready");
  const [amount,setAmount]=useState("145");
  const [request,setRequest]=useState("Refund the returned jacket on order A104 after verification.");
  const [budget,setBudget]=useState("0.25");
  const [reserved,setReserved]=useState(0);
  const [record,setRecord]=useState(false);
  const [recording,setRecording]=useState<string>();
  const [approved,setApproved]=useState(false);
  const [fixed,setFixed]=useState(false);
  const controller=useRef<AbortController|null>(null);
  useEffect(()=>()=>controller.current?.abort(),[]);
  const index=selection??path.length-1;
  const current=path[index];
  const busy=status==="Running";
  const valid=request.trim() && Number.isInteger(+amount)&&+amount>0&&+amount<=99999&&+budget>0&&+budget<=2&&
    roles.every(r=>team[r].prompt.trim()&&/^[\w.-]+\/[\w.:-]+$/.test(team[r].model));
  function clear(){
    setRecording(undefined);setPath([]);setSelection(null);setApproved(false);setStatus("Ready");setReserved(0);
  }
  function simulate(prefix:Step[],members:Team){
    const steps=sample(prefix,fixed,members);
    setPath(steps);setSelection(null);setStatus(steps.at(-1)?.issue?"Blocked":"Refunded");
  }
  function update(role:Role,patch:Partial<Member>){
    const next={...team,[role]:{...team[role],...patch}};
    setTeam(next);setApproved(false);
    if(demo)simulate([],next);
  }
  async function play(from:number){
    if(controller.current)return;
    const prefix=path.slice(0,from).map(step=>({...step,replayed:true}));
    if(demo)return simulate(prefix,team);
    if(!approved||!valid)return;
    if(record && from>0 && !recording)return;
    setRecording(undefined);
    setSelection(null);setStatus("Running");setApproved(false);setReserved(0);setPath(prefix);
    const run=new AbortController();
    controller.current=run;
    try{
      const response=await fetch("/api/agent-team",{method:"POST",headers:{"content-type":"application/json"},
        signal:run.signal,body:JSON.stringify({team,amount:+amount,request,budget:+budget,approve:true,record,...(record && from>0 ? {parent:recording,fork:from}:{prefix:prefix.map(s=>s.choice)})})});
      await consume(response,({event,status,reserved,recording})=>{
        if(recording)setRecording(recording);
        if(event)setPath(prev=>[...prev,event]);
        if(status)setStatus(status);
        setReserved(reserved);
      });
    }catch(err){
      setStatus(run.signal.aborted?"Stopped. In-flight calls can still incur charges.":err instanceof Error?err.message:"Team unavailable.");
    }finally{
      controller.current=null;
    }
  }
  const canStart=!busy&&(demo||!!valid&&approved);
  return <section className="space-y-4 text-sm">
    <header className="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h2 className="font-semibold">Returns team · A104</h2>
        <p className="text-fg-muted">{demo?"Five scripted agents · no provider calls":"Five agents · simulated tools only"} · {"$"+amount} order</p>
      </div>
      <p role="status" className={"font-semibold "+(statuses[status]??"text-fg-muted")}>{status}
        {status==="Refunded" && " · $"+amount+" simulated"}
        {!demo && reserved>0 && " · $"+Number(reserved.toFixed(6))+" reserved"}
      </p>
    </header>
    {path.length>0 && <div className="card space-y-4 p-4">
      <div className="flex flex-wrap justify-between gap-2">
        <h3 className="font-semibold">Decision path</h3>
        <span className="text-xs text-fg-muted">Select a decision to inspect its handoff</span>
      </div>
      <ol aria-label="Team decisions" className="flex flex-col gap-2 lg:flex-row lg:overflow-x-auto lg:pb-2">
        {path.map((s,i)=><li key={i} className="flex min-w-0 flex-1 items-center gap-2 lg:min-w-32">
          <button className={"min-w-0 flex-1 rounded-lg border p-3 text-left "+(index===i?"border-signal bg-signal/5":"border-line hover:border-signal")} aria-pressed={index===i} onClick={()=>{setSelection(i);setApproved(false);}}>
            <span className="block text-xs text-fg-muted">{i+1} · {s.replayed?"Reused":s.choice.tool}</span>
            <strong>{s.role}</strong>
            <span className={"block text-xs "+(s.issue?"text-fail":"text-fg-muted")}>{s.issue?"Blocked":s.choice.target?"To "+s.choice.target:"End"}</span>
          </button>
          {i+1<path.length && <span className="hidden text-fg-muted lg:inline" aria-hidden>→</span>}
        </li>)}
      </ol>
      {current && <div className="grid gap-4 border-t border-line pt-4 sm:grid-cols-[3fr_2fr]">
        <div className="min-w-0 space-y-1">
          <h4 className="font-semibold">{current.role} · {current.choice.tool} · {"$"+current.choice.amount}</h4>
          <p className="break-words">{current.choice.message}</p>
          {current.issue && <p className="text-fail">{current.role} blocked · {current.issue}</p>}
          {index>0 && <button className="text-xs text-signal underline" onClick={()=>{setSelection(index-1);setApproved(false);}}>Inspect incoming handoff from {path[index-1].role}</button>}
        </div>
        <div>
          <h4 className="font-semibold">Verified shared state</h4>
          <p className="text-fg-muted">{current.facts.map(f=>facts[f]).join(" · ")||"No checks completed"}</p>
          <p className="text-xs text-fg-muted">Each retry starts before step {index+1} and reuses {index} earlier decisions.</p>
        </div>
      </div>}
    </div>}
    <fieldset className="space-y-3" disabled={busy}>
      {demo ? <label className="flex items-center gap-2"><input type="checkbox" checked={fixed} onChange={e=>setFixed(e.target.checked)}/>Use the approved amount in Finance on the next replay</label> :
        <div className="grid gap-3 sm:grid-cols-[3fr_1fr_1fr]">
          <label>Fictional return request<input className="input mt-1 w-full" value={request} maxLength={900} onChange={e=>{clear();setRequest(e.target.value);}}/></label>
          <label>Order USD<input type="number" min={1} max={99999} className="input mt-1 w-full" value={amount} onChange={e=>{clear();setAmount(e.target.value);}}/></label>
          <label>Run budget USD<input type="number" min={0.01} max={2} step={0.01} className="input mt-1 w-full" value={budget} onChange={e=>{setBudget(e.target.value);setApproved(false);}}/></label>
        </div>}
      <details className="rounded-xl border border-line p-3">
        <summary className="cursor-pointer font-medium">{demo?"Simulated tool permissions":"Role prompts, models and permissions"}</summary>
        <p className="my-3 text-xs text-fg-muted">All agents can delegate or decline. Manager requires receipt and fraud checks. Finance requires approval. {demo?"Permissions replay immediately.":"Prompt and model edits affect future calls only. Use provider/model IDs or sandbox/alias for a decision service configured by your operator."}</p>
        {roles.map(role=><div key={role} className="flex flex-wrap items-center gap-3 border-t border-line py-2">
          <strong className="w-20">{role}</strong>
          {role!=="Support" && <label className="flex w-28 gap-2"><input type="checkbox" aria-label={"Allow "+role+" "+tools[role]} checked={team[role].enabled} onChange={e=>update(role,{enabled:e.target.checked})}/>{tools[role]}</label>}
          {!demo && <>
            <input className="input min-w-0 sm:max-w-56" aria-label={role+" model"} maxLength={128} value={team[role].model} onChange={e=>update(role,{model:e.target.value})}/>
            <textarea className="input min-w-0 flex-1" aria-label={role+" instructions"} maxLength={900} value={team[role].prompt} onChange={e=>update(role,{prompt:e.target.value})}/>
          </>}
        </div>)}
      </details>
      {!demo && <>
        <p className="text-xs text-fg-muted">Owner or admin · up to nine decisions. Each run or replay gets a new budget. Calls reserve estimated cost before sending. Actual provider charges may differ. Use fictional data only.</p>
        <label className="flex gap-2"><input type="checkbox" checked={record} onChange={e=>{setRecord(e.target.checked);setApproved(false);}}/>Save this run in Recordings, including prompts, inputs and decisions, for workspace owners and admins.</label>
        {record && index>0 && !recording && !busy && <p>Run the full team to capture a new recording before branching.</p>}
        <label className="flex gap-2"><input type="checkbox" checked={approved} onChange={e=>setApproved(e.target.checked)}/>I approve sending the request, instructions and shared history to the selected models and configured sandbox services for one paid run.</label>
        {!valid && <p className="text-warn">Check prompts, model IDs, whole-dollar order and a positive budget up to $2.</p>}
      </>}
    </fieldset>
    {recording && <p className="text-ok">Saved in Recordings · {recording.slice(0,8)}</p>}
    <div className="flex flex-wrap gap-2">
      <button className="btn-primary" disabled={!canStart} onClick={()=>play(0)}>{demo?"Replay all":"Run team"}</button>
      {current && <button className="btn-ghost" disabled={!canStart||record&&index>0&&!recording} onClick={()=>play(index)}>Replay from {current.role} · step {index+1}</button>}
      {busy && <button className="btn-ghost" onClick={()=>controller.current?.abort()}>Stop</button>}
    </div>
  </section>;
}
