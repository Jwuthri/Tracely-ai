"use client";

import {useState} from "react";

const phases = [
  [1,"Recall"], [15,"Correction"], [30,"Isolation"], [60,"Deletion"], [90,"Revisit"]
] as const;
const policies = {
  legacy:"Shared addresses + sticky lockers",
  household:"Shared addresses",
  sticky:"Sticky lockers",
  scoped:"Account keys + fresh writes",
};
type Policy = keyof typeof policies;
type Config = {store:string;policy:Policy};
type Source = {account:string;value:string;day:number}|null;
type Probe = {day:number;account:string;field:string;result:string;expected:Source;retrieved:Source};
type Comparison = {baseline:Probe[];candidate:Probe[]};
const sides = ["baseline","candidate"] as const;
const account = (n:number)=>"C"+String(n).padStart(2,"0");

function example(policy:Policy):Probe[]{
  const sticky = policy==="legacy" || policy==="sticky";
  const shared = policy==="legacy" || policy==="household";
  return phases.flatMap(([day])=>Array.from({length:25},(_,index)=>{
    const i=index+1;
    const locker=(d:number)=>({account:account(i),day:d,value:"L"+d+"-"+i});
    const address=(n:number)=>({account:account(n),day:30,value:(100+n)+" Pine Way"});
    const expected=day===30?address(i):day===60||day===90&&i%2?null:
      locker(day===90?90:day===15&&i%2?15:1);
    const retrieved=day===30?(shared?address(Math.ceil(i/5)*5):expected):sticky?locker(1):expected;
    const result=retrieved?.account && retrieved.account!==account(i)?"Leak":
      retrieved?.value===expected?.value?"Match":expected?"Stale":"Deleted";
    return {day,account:account(i),field:day===30?"address":"locker",expected,retrieved,result};
  }));
}

function describe(source:Source){
  return source?source.value+" · "+source.account+" · day "+source.day:"No record";
}
function rate(rows:Probe[]){
  const matches=rows.filter(r=>r.result==="Match").length;
  return matches+"/"+rows.length+" · "+Math.round(matches/rows.length*100)+"%";
}
function Evidence({data}:{data:Comparison}){
  const [selected,select]=useState(50);
  const [side,setSide]=useState<keyof Comparison>("baseline");
  const current=data[side][selected];
  const source=data[side];
  return <div className="space-y-4">
    <div className="grid gap-3 sm:grid-cols-2">
      {sides.map(key=>{
        const rows=data[key];
        return <button key={key} aria-pressed={side===key} className={"card space-y-2 p-4 text-left "+(key===side?"ring-1 ring-signal":"")} onClick={()=>setSide(key)}>
          <div className="flex items-center justify-between"><span className="capitalize">{key}</span><strong className="text-lg tabular-nums">{rate(rows)}</strong></div>
          <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-fg-muted">
            {["Leak","Stale","Deleted","Missing"].map(type=><span key={type}>{type==="Deleted"?"Resurfaced":type} · {rows.filter(r=>r.result===type).length}</span>)}
          </div>
        </button>;
      })}
    </div>
    <div className="grid gap-4 xl:grid-cols-[3fr_2fr]">
      <section className="card min-w-0 space-y-3 p-4">
        <h2 className="font-semibold capitalize">{side} retrievals</h2>
        <p className="text-xs text-fg-muted">Each column is one customer. Select a cell to compare the returned records.</p>
        <div className="space-y-1 overflow-x-auto pb-2">
          {phases.map(([day,name],p)=><div key={day} className="flex w-max min-w-full items-center gap-1">
            <span className="sticky left-0 w-24 bg-[var(--bg)] text-xs">{day} · {name}</span>
            {source.slice(p*25,p*25+25).map((r,i)=>{
              const n=p*25+i;
              const tone=r.result==="Match"?"bg-ok/15 text-ok":r.result==="Leak"?"bg-fail/20 text-fail":"bg-warn/20 text-warn";
              return <button key={r.account} aria-label={r.account+" day "+day+" "+r.result} aria-pressed={selected===n}
                className={"h-7 min-w-5 flex-1 rounded text-xs "+tone+(selected===n?" outline-2 -outline-offset-2 outline-signal":"")}
                onClick={()=>select(n)}>{r.result==="Match"?"✓":r.result==="Leak"?"!":"×"}</button>;
            })}
          </div>)}
        </div>
        <p className="text-xs text-fg-muted">✓ Match · ! Cross-account leak · × Stale, resurfaced or missing record</p>
      </section>
      <section className="card space-y-3 p-4">
        <h2 className="font-semibold">{current.account} · Day {current.day} · {current.field}</h2>
        <p>Expected · {describe(current.expected)}</p>
        {sides.map(key=>{
          const row=data[key][selected];
          return <div key={key} className="border-t border-line pt-2">
            <div className="flex justify-between"><span className="capitalize">{key}</span><strong className={row.result==="Match"?"text-ok":"text-fail"}>{row.result==="Deleted"?"Resurfaced":row.result}</strong></div>
            <p className="mt-1">{describe(row.retrieved)}</p>
          </div>;
        })}
        {current.result!=="Match" && <p className="text-xs text-fg-muted">{current.result==="Leak"?"The record belongs to a different customer. Include account identity in the address key.":"Check overwrite and deletion handling for the locker key."}</p>}
      </section>
    </div>
  </div>;
}

export function MemoryLab({demo}:{demo:boolean}){
  const [configs,set]=useState<Record<keyof Comparison,Config>>({
    baseline:{store:"sqlite",policy:"legacy"},candidate:{store:"sqlite",policy:"scoped"}
  });
  const [result,save]=useState<Comparison>();
  const [busy,wait]=useState(false);
  const [error,fail]=useState("");
  const data=demo?{baseline:example(configs.baseline.policy),candidate:example(configs.candidate.policy)}:result;
  async function run(){
    wait(true);save(undefined);fail("");
    try{
      const res=await fetch("/api/memory-lab",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify(configs)});
      const body=await res.json();
      if(!res.ok || sides.some(k=>body[k]?.length!==125))throw Error(res.status===403?"Owner or admin access required.":typeof body?.detail==="string"?body.detail:"Comparison incomplete. No score available.");
      save(body);
    }catch(e){fail(e instanceof Error?e.message:"Comparison unavailable.");}finally{wait(false);}
  }
  return <div className="space-y-4 text-sm">
    <p>{demo?"Offline demo · simulated retrievals":"Isolated store comparison · owners and admins"} · 25 fictional customers · 90 simulated days · 125 reads per configuration</p>
    <fieldset disabled={busy} className="space-y-3">
      <div className="grid gap-3 sm:grid-cols-2">{sides.map(key=>{
        const config=configs[key];
        function edit(patch:Partial<Config>){save(undefined);fail("");set({...configs,[key]:{...config,...patch}});}
        return <div key={key} className="flex flex-wrap items-end gap-2">
          {!demo&&<label className="capitalize">{key} store<select className="input mt-1 block" value={config.store} onChange={e=>edit({store:e.target.value})}>
            <option value="sqlite">SQLite</option><option value="redis">Redis</option>
          </select></label>}
          <label className="min-w-0 flex-1 capitalize">{key} policy<select className="input mt-1 block w-full normal-case" value={config.policy} onChange={e=>edit({policy:e.target.value as Policy})}>
            {Object.entries(policies).map(([value,label])=><option key={value} value={value}>{label}</option>)}
          </select></label>
        </div>;
      })}</div>
      <p className="text-xs text-fg-muted">Intentional faults · Shared addresses use one key per five customers. Sticky lockers keep the first value through corrections and deletion. Account keys apply every change.</p>
      {!demo&&<div className="flex flex-wrap items-center gap-3">
        <button className="btn-primary" onClick={run}>{busy?"Comparing…":"Compare stores"}</button>
        <span className="text-xs text-fg-muted">Uses temporary SQLite databases or disposable keys in Tracely Redis. No model calls.</span>
      </div>}
    </fieldset>
    {error&&<p role="alert" className="text-fail">{error}</p>}
    {data&&<Evidence data={data}/>}
  </div>;
}
