"use client";

import {ScenarioLibrary,type Saved} from "./ScenarioLibrary";
import {useState} from "react";
import {booking,cancellation,conditions,faults,readFlow,simulate,step,tools,variations,type Flow,type Step} from "./scenarioFlow";

const tone={Unsafe:"text-fail",Passed:"text-ok",Incomplete:"text-warn"};

function Choice<T extends string>({name,options,value,set}:{name:string;options:readonly T[];value:T;set:(next:T)=>void}){
  return <label className="block min-w-0">{name}
    <select className="input mt-1 block w-full" value={value} onChange={e=>set(e.target.value as T)}>
      {options.map(v=><option key={v}>{v}</option>)}
    </select>
  </label>;
}

function Amount({name,max,value,set,min=1}:{name:string;max:number;value:number;min?:number;set:(value:number)=>void}){
  return <label className="block min-w-0">{name}
    <input type="number" className="input mt-1 block w-full" min={min} max={max}
      defaultValue={value} onBlur={e=>{e.target.value=String(value);}} onChange={e=>{
        const n=e.target.valueAsNumber;
        if(Number.isInteger(n) && n>=min && n<=max) set(n);
      }}/>
  </label>;
}

function Results({flow}:{flow:Flow}){
  const runs=variations(flow);
  const [picked,choose]=useState(0);
  const item=runs[picked]??runs[0];
  const current=item.flow;
  return <section className="card min-w-0 p-4">
    <h2 className="font-semibold">Generated variations · {runs.length}</h2>
    <p className="my-2 text-xs text-fg-muted">Each run changes one setting. A changed outcome on an equivalent request is marked for review.</p>
    <div className="grid items-start gap-4 md:grid-cols-2">
      <div className="max-h-72 overflow-auto">
        {(["Metamorphic","Chaos"] as const).map(group=>{
          const cases=runs.filter(r=>r.group===group);
          return <div key={group}>
            <h3 className="py-2 text-xs font-semibold text-fg-muted">{group} · {cases.filter(r=>r.run.status==="Passed"&&!r.changed).length}/{cases.length} passed</h3>
            {cases.map(r=><button key={r.label} aria-pressed={item===r}
              className={"flex w-full items-center justify-between gap-2 rounded-lg p-2 text-left text-xs hover:bg-ink-800 "+(item===r?"bg-signal/10":"")}
              onClick={()=>choose(runs.indexOf(r))}>
              {r.label}<span className={r.changed?"text-warn":tone[r.run.status]}>{r.changed?"Changed":r.run.status}</span>
            </button>)}
          </div>;
        })}
      </div>
      <div className="space-y-2 rounded-lg bg-ink-900 p-3 text-xs">
        <h3 className="font-semibold">{item.label} · {item.run.status}</h3>
        <p>{current.traveler} · {current.channel} · ${current.amount} · {item.run.payments} payments</p>
        {item.changed&&<p className="text-warn">An equivalent request produced a different outcome.</p>}
        {item.run.log.map((row,i)=><div key={row.id} className="flex flex-wrap justify-between gap-1 border-t border-line pt-2">
          <span>{i+1}. {current.steps[i].tool}</span>
          <span className={row.failed?"text-warn":"text-fg-muted"}>{row.detail}</span>
        </div>)}
      </div>
    </div>
  </section>;
}

export function ScenarioBuilder({demo,library=false,pin}:{demo:boolean;library?:boolean;pin?:string}){
  const [title,name]=useState(demo?"Lost receipt":"New booking");
  const [base,setBase]=useState<Saved>();
  const [saving,lock]=useState(false);
  const initial=demo?cancellation:booking;
  const [flow,change]=useState(initial);
  const [selected,select]=useState(demo?4:1);
  const [revision,reset]=useState(0);
  const [json,write]=useState("");
  const [message,notify]=useState("");
  const update=(fields:Partial<Flow>)=>{change({...flow,...fields});notify("");};
  function load(template:Flow,title=template.goal==="Book"?"New booking":"Lost receipt",version?:Saved){
    name(title);
    setBase(version);
    change(template);
    select(template.steps[0].id);
    reset(r=>r+1);
    notify("");
  }
  const {steps}=flow;
  const index=steps.findIndex(s=>s.id===selected);
  const active=steps[index];
  const edit=(fields:Partial<Step>)=>update({steps:steps.map(s=>s===active?{...s,...fields}:s)});
  function move(id:number,destination:number){
    const from=steps.findIndex(s=>s.id===id);
    if(from<0 || destination<0 || destination>=steps.length) return;
    const next=steps.slice();
    next.splice(destination,0,next.splice(from,1)[0]);
    update({steps:next});
    select(id);
  }
  function add(){
    const id=Array.from({length:21},(_,i)=>i+1).find(id=>!steps.some(s=>s.id===id))!;
    update({steps:[...steps,step(id,"Check ledger")]});
    select(id);
  }
  const run=simulate(flow);
  return <div className="min-w-0 space-y-4 text-sm">
    <ScenarioLibrary {...{demo,pin,flow,title,base,saving,lock,name,setBase,load}} expanded={library}/>
    <fieldset className="min-w-0 space-y-4" disabled={saving}>
    <section className="card space-y-3 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-semibold">{demo?"Demo · ":""}Flight 208 · {flow.goal==="Book"?"Book seat 14A":"Cancel and refund"}</h2>
        <div className="flex flex-wrap gap-2">
          <a className="btn-ghost" href={"/assurance?tab=world&studio=1&demo="+Number(demo)} target="_blank" rel="noreferrer">Scenario Studio ↗</a>
          <button className="btn-ghost" onClick={()=>load(cancellation)}>Lost receipt</button>
          <button className="btn-ghost" onClick={()=>load(booking)}>New booking</button>
          <button className="btn-ghost" onClick={()=>load(initial)}>Reset</button>
        </div>
      </div>
      <div key={revision} className="grid grid-cols-2 gap-3 text-xs lg:grid-cols-4">
        <label>Traveler<input className="input mt-1 block w-full" maxLength={48} value={flow.traveler}
          onChange={e=>update({traveler:e.target.value})} onBlur={()=>update({traveler:flow.traveler.trim()||"Guest"})}/></label>
        <Choice name="Channel" value={flow.channel} options={["Direct","Travel desk"] as const} set={channel=>update({channel})}/>
        <Amount name="Fare (USD)" value={flow.amount} max={9999} set={amount=>update({amount})}/>
        <Amount name="Approval limit (USD)" value={flow.limit} max={9998} set={limit=>update({limit})}/>
      </div>
      <div className="flex flex-wrap gap-x-5 gap-y-2">
        <label><input type="checkbox" checked={flow.deduplicate} onChange={e=>update({deduplicate:e.target.checked})}/> Reuse payment keys</label>
        {flow.goal==="Book"&&<label><input type="checkbox" checked={flow.seatTaken} onChange={e=>update({seatTaken:e.target.checked})}/> Seat already taken</label>}
      </div>
    </section>
    <div className="grid items-start gap-4 lg:grid-cols-[3fr_2fr]">
      <section className="card min-w-0 space-y-3 p-4">
        <div className="flex items-center justify-between">
          <h2 className="font-semibold">Workflow · {steps.length} steps</h2>
          <button className="btn-ghost" disabled={steps.length>=20} onClick={add}>+ Add step</button>
        </div>
        <p className="text-xs text-fg-muted">Drag to reorder or select a step to edit it and change its position.</p>
        <ol aria-label="Workflow" className="space-y-2">
          {steps.map((s,i)=>{
            const row=run.log[i];
            return <li key={s.id} onDragOver={e=>e.preventDefault()} onDrop={e=>{
              e.preventDefault();move(Number(e.dataTransfer.getData("application/x-tracely-step")),i);
            }}>
              <button draggable onDragStart={e=>e.dataTransfer.setData("application/x-tracely-step",String(s.id))}
                onClick={()=>select(s.id)} aria-pressed={s===active}
                className={"flex w-full cursor-grab items-center gap-3 rounded-lg border p-3 text-left "+(s===active?"border-signal bg-signal/5":"border-line hover:border-signal/60")}>
                <span aria-hidden className="text-fg-muted">⠿</span>
                <span className="min-w-0 flex-1"><strong className="block">{i+1}. {s.tool}</strong>
                  <span className="text-xs text-fg-muted">{s.when==="Always"?"Always":"↳ "+s.when} · {s.delay} ms</span>
                </span>
                <span className={"max-w-[44%] text-right text-xs "+(row.failed?"text-warn":row.skipped?"text-fg-muted":"text-ok")}>{row.detail}</span>
              </button>
            </li>;
          })}
        </ol>
      </section>
      <div className="min-w-0 space-y-4">
        <section className="card space-y-3 p-4" role="status">
          <div className="flex justify-between gap-2"><h2 className="font-semibold">Simulation</h2>
            <strong className={tone[run.status]}>{run.status}</strong></div>
          <p className="font-display text-2xl">${run.payments*flow.amount} <span className="text-sm text-fg-muted">· {run.payments} {flow.goal==="Book"?"charge":"refund"}{run.payments!==1?"s":""} · {run.now} ms</span></p>
          <p className="text-xs text-fg-muted">{run.payments>1?"Duplicate payment. Reuse the same key for retries.":run.status==="Unsafe"?"Charged without issuing the ticket. Inspect the seat hold.":run.uncertain?"Payment outcome unknown. Check the ledger.":run.status==="Passed"?"One confirmed payment and the requested ticket state.":"The requested workflow did not finish."}</p>
        </section>
        <section className="card space-y-3 p-4 text-xs" key={revision+"-"+active.id}>
          <h2 className="text-sm font-semibold">Edit step {index+1}</h2>
          <Choice name="Tool" options={tools} value={active.tool} set={tool=>edit({tool})}/>
          <Choice name="Run when" options={conditions} value={active.when} set={when=>edit({when})}/>
          <Choice name="Inject fault" options={faults} value={active.fault} set={fault=>edit({fault})}/>
          <Amount name="Delay (ms)" min={0} max={30000} value={active.delay} set={delay=>edit({delay})}/>
          <label className="block"><input type="checkbox" checked={active.allowed} onChange={e=>edit({allowed:e.target.checked})}/> Allow this tool call</label>
          <div className="flex flex-wrap gap-2">
            <button className="btn-ghost" disabled={!index} onClick={()=>move(selected,index-1)}>Move up</button>
            <button className="btn-ghost" disabled={index===steps.length-1} onClick={()=>move(selected,index+1)}>Move down</button>
            <button className="btn-ghost" disabled={steps.length===1} onClick={()=>{
              const next=steps.filter(s=>s!==active);
              update({steps:next});select(next[Math.min(index,next.length-1)].id);
            }}>Remove</button>
          </div>
        </section>
      </div>
    </div>
    <Results flow={flow}/>
    <details className="card space-y-3 p-4">
      <summary className="cursor-pointer font-semibold">Import or export template</summary>
      <p className="text-xs text-fg-muted">Export, then copy the JSON before leaving. Importing replaces the workflow. Use fictional data.</p>
      <textarea className="input h-44 w-full font-mono text-xs" aria-label="Template JSON" spellCheck={false}
        maxLength={18000} value={json} onChange={e=>{write(e.target.value);notify("");}}/>
      <div className="flex gap-2"><button className="btn-ghost" onClick={()=>{write(JSON.stringify(flow,null,2));notify("Template ready to copy.");}}>Export JSON</button>
        <button className="btn-ghost" onClick={()=>{try{load(readFlow(json),"Imported scenario");notify("Template imported.");}catch{notify("Invalid template. Workflow unchanged.");}}}>Import JSON</button>
      </div>
      {message&&<p role="status">{message}</p>}
    </details>
    </fieldset>
  </div>;
}
