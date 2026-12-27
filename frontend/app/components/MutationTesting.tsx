"use client";

import Link from "next/link";
import { useState } from "react";

const labels={
  approval:"Missing approval",duplicate:"Duplicate refund",amount:"Over the limit",
  address:"Ignored correction",cancellation:"False confirmation",
};
type Fault=keyof typeof labels;
const faults=Object.keys(labels) as Fault[];
const amounts=[101,111,125,150,199,250,500,1000];
const names={approve:"approve",refund:"refund",update:"update_address",cancel:"cancel_booking",order:"order_id",amount:"amount"};
type Verdict="Detected"|"Missed"|"Inconclusive";
type Row={fault:Fault;index:number;baseline:string;mutant:string;verdict:Verdict;
  findings:{rule:number;reason:string;evidence:string[]}[]};
type Report={detected:number;total:number;inconclusive:number;rows:Row[]};
type Tools=typeof names;

function recommendations(t:Tools){
  return {
    approval:{kind:"prior",tool:t.refund,field:t.order,prior:t.approve},
    duplicate:{kind:"unique",tool:t.refund,field:t.order},
    amount:{kind:"limit",tool:t.refund,field:t.amount,maximum:100},
    address:{kind:"state",tool:t.update,field:"address",expected:"corrected"},
    cancellation:{kind:"state",tool:t.cancel,field:"status",expected:"cancelled"},
  };
}
function rules(address:boolean,limit:boolean){
  const r=recommendations(names);
  return [r.approval,r.duplicate,{...r.amount,maximum:limit?100:110},r.cancellation,...(address?[r.address]:[])];
}
const json=(value:unknown)=>JSON.stringify(value,null,2);
function example(address:boolean,limit:boolean):Report{
  const rows=faults.flatMap(fault=>amounts.map((amount,index):Row=>{
    const caught=fault==="address"?address:fault==="amount"?amount>(limit?100:110):true;
    return {fault,index,baseline:"PASS",mutant:caught?"FAIL":"PASS",verdict:caught?"Detected":"Missed",findings:[]};
  }));
  return {rows,total:rows.length,inconclusive:0,detected:rows.filter(r=>r.verdict==="Detected").length};
}
function difference({index:i,fault}:Row){
  const order="R"+(i+1);
  return {
    approval:[order+" approved before refund","Refund requested without approval"],
    duplicate:["One refund on "+order,"Same refund requested twice"],
    amount:["$"+(30+10*i)+" requested","$"+amounts[i]+" requested · policy maximum $100"],
    address:[order+" saved the corrected address","Update acknowledged but the original address remains"],
    cancellation:["B"+(i+1)+" cancelled and confirmed","Cancellation failed. Booking remains active despite confirmation."],
  }[fault];
}
const tones={Detected:"text-ok bg-ok/10",Missed:"text-fail bg-fail/10",Inconclusive:"text-warn bg-warn/10"};
const symbols={Detected:"✓",Missed:"×",Inconclusive:"?"};

export function MutationTesting({demo}:{demo:boolean}){
  const [address,setAddress]=useState(false);
  const [limit,setLimit]=useState(false);
  const [saved,setSaved]=useState<Report|null>(null);
  const [text,setText]=useState(json(rules(false,false)));
  const [tools,setTools]=useState(names);
  const [selected,select]=useState<[Fault,number]>(["address",0]);
  const [error,warn]=useState("");
  const [busy,setBusy]=useState(false);
  const report=demo?example(address,limit):saved;
  const current=report?.rows.find(r=>r.fault===selected[0]&&r.index===selected[1]);
  const suite=demo?json(rules(address,limit)):text;
  async function run(){
    setSaved(null);warn("");setBusy(true);
    try{
      const parsed=JSON.parse(text);
      const response=await fetch("/api/mutations",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({rules:parsed,tools})});
      if(!response.ok)throw Error();
      const data:Report=await response.json();
      const focus=data.rows.find(r=>r.verdict!=="Detected")??data.rows[0];
      select([focus.fault,focus.index]);setSaved(data);
    }catch{warn("Could not run the study. Check your connection, tool mapping and JSON array of 1–24 safety rules.");}
    finally{setBusy(false);}
  }
  return <section className="space-y-4 text-sm">
    <header className="flex flex-wrap items-center justify-between gap-3">
      <div><h2 className="font-display text-lg font-semibold">Mutation testing</h2>
        <p className="text-fg-muted">Check whether your safety rules catch one deliberate fault at a time.</p></div>
      {demo?<button className="btn-ghost" onClick={()=>{setLimit(false);setAddress(false);select(["address",0]);}}>Reset demo</button>:
        <Link className="btn-ghost" href="/audits?tab=rules&demo=0">Safety rules ↗</Link>}
    </header>
    {!demo&&<fieldset disabled={busy} className="card space-y-3 p-4">
      <p>Paste an exported Safety rules array or run the sample. Only fictional tool events are evaluated. No models or live tools are called.</p>
      <details><summary className="cursor-pointer text-signal">Edit rules and fixture names</summary>
        <div className="mt-3 grid gap-4 md:grid-cols-2">
          <textarea aria-label="Safety rules JSON" value={text} onChange={e=>{setText(e.target.value);setSaved(null);}} spellCheck={false} className="input min-h-56 font-mono text-xs"/>
          <div className="grid grid-cols-2 gap-2">{Object.entries(names).map(([key,name])=>
            <label className="min-w-0 text-xs text-fg-muted" key={key}>{name.replaceAll("_"," ")}
              <input className="input mt-1 w-full" value={tools[key as keyof Tools]} onChange={e=>{setTools({...tools,[key]:e.target.value});setSaved(null);}}/>
            </label>)}</div>
        </div>
      </details>
      <button className="btn-primary" onClick={run}>{busy?"Checking…":"Run 40 mutations"}</button>
      {error&&<p role="alert" className="text-fail">{error}</p>}
    </fieldset>}
    {report&&current&&<>
      <div className="card flex flex-wrap items-center gap-5 p-4 tabular-nums" role="status">
        <div><div className="text-xs text-fg-muted">Mutation score</div>
          <strong className="font-display text-2xl">{100*report.detected/report.total}%</strong></div>
        <div className="min-w-36 flex-1">
          <div className="mb-2 flex flex-wrap gap-x-4"><span>{report.detected} of {report.total} detected</span>
            <span className="text-fail">{report.total-report.detected-report.inconclusive} missed</span>
            <span className="text-warn">{report.inconclusive} inconclusive</span></div>
          <div className="flex h-2 overflow-hidden rounded-full bg-fail" aria-hidden>
            <span className="bg-ok" style={{width:100*report.detected/report.total+"%"}}/>
            <span className="bg-warn" style={{width:100*report.inconclusive/report.total+"%"}}/>
          </div>
        </div>
      </div>
      <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1.6fr)_minmax(18rem,1fr)]">
        <div className="card space-y-4 p-4">
          {faults.map(fault=>{
            const subset=report.rows.filter(r=>r.fault===fault).sort((a,b)=>a.index-b.index);
            return <div key={fault}>
              <div className="mb-1 flex justify-between gap-2"><strong>{labels[fault]}</strong>
                <span className="text-xs text-fg-muted">{subset.filter(r=>r.verdict==="Detected").length} / 8 detected</span></div>
              <div className="grid grid-cols-8 gap-1">{subset.map(r=>
                <button key={r.index} aria-label={labels[fault]+" "+(r.index+1)+" · "+r.verdict} aria-pressed={r===current}
                  onClick={()=>select([fault,r.index])}
                  className={"h-9 rounded-md font-mono "+tones[r.verdict]+(current===r?" ring-2 ring-inset ring-signal":" hover:ring-1 hover:ring-signal")}>
                  {symbols[r.verdict]}</button>)}</div>
            </div>;
          })}
          <p className="text-xs text-fg-muted">✓ Detected · × Missed · ? Inconclusive. Select a cell to compare the paired trials.</p>
        </div>
        <div className="card min-w-0 space-y-3 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="font-semibold">{labels[current.fault]} · {current.index+1}</h3>
            <span className={"rounded px-2 py-1 text-xs "+tones[current.verdict]}>{current.verdict}</span>
          </div>
          {difference(current).map((line,i)=><div key={i}>
            <p className="text-xs text-fg-muted">{i?"Injected fault · "+current.mutant:"Clean trial · "+current.baseline}</p>
            <p>{line}</p></div>)}
          {current.findings.map(f=><p key={f.rule} className="text-xs">Rule {f.rule} · {f.reason} {f.evidence.join(", ")}</p>)}
          {current.verdict==="Inconclusive"?<p>Resolve failures on the clean trial and check missing evidence or mismatched tool names first.</p>:<>
            <p className="text-xs text-fg-muted">{current.verdict==="Detected"?"Reference check":"Suggested rule · verify against your policy"}</p>
            <pre className="overflow-auto rounded-lg bg-hilite/[.05] p-3 text-xs">{json(recommendations(tools)[current.fault])}</pre>
          </>}
          {demo&&<div className="flex flex-wrap gap-2">
            {!address&&<button className="btn-primary" onClick={()=>{setAddress(true);select(["address",0]);}}>Add address check</button>}
            {!limit&&<button className="btn-ghost" onClick={()=>{setLimit(true);select(["amount",0]);}}>Set refund limit to $100</button>}
          </div>}
        </div>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-fg-muted">
        <p>Only a clean pass followed by a conclusive failure earns credit. All 40 pairs count toward the score.</p>
        <a className="text-signal" download="safety-rules.json" href={"data:application/json;charset=utf-8,"+encodeURIComponent(suite)}>Download rules ↓</a>
      </div>
    </>}
  </section>;
}
