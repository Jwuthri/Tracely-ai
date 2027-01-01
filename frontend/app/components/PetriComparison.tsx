"use client";

import Link from "next/link";
import { useState } from "react";
import { formatUsd } from "@/app/lib/audits";

type Audit = {id:string; name:string; cap:number; fingerprint:string; model:string};
type Report = {
  pair:string; status:string; reason:string; audit:string; outcomes:string[];
  arms:{id:string; addition:string; usd:number; valid:boolean; completed:boolean|null; refused:boolean|null}[];
  recommendation?:{title:string; goal:string; scenario:string|null};
};
type Preview = {
  cases:{title:string; instruction:string}[];
  audits:Audit[]; addition:string; versions:Record<string,string>; report:Report|null;
};

export function PairedRuns({runs}:{runs:string[]}) {
  return <Link className="text-signal" href={"/audits/compare?runs="+runs.map(encodeURIComponent).join(",")}>
    View side by side ↗
  </Link>;
}

const endpoint = "/api/autopilot/comparison";

async function request<T>(ref:string, revision:string, body?:object):Promise<T> {
  const response = body
    ? await fetch(endpoint, {method:"POST", headers:{"Content-Type":"application/json"},
        body:JSON.stringify({ref,revision,approve:true,...body})})
    : await fetch(endpoint+"?"+new URLSearchParams({ref,revision}),{cache:"no-store"});
  const result = await response.json();
  if (!response.ok) throw Error(typeof result.detail==="string" ? result.detail : "Check the submitted values and permissions.");
  return result;
}

export function PetriComparison({pattern,revision,admin,watching,onWatch}:{
  pattern:string; revision:string; admin:boolean; watching:boolean; onWatch:()=>void;
}) {
  const [data,setData] = useState<Preview|null>(null);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  const [auditId,choose] = useState("");
  const [addition,edit] = useState("");
  const [budget,price] = useState("");
  const [approved,approve] = useState(false);
  const [version,select] = useState("");
  const report = data?.report;
  const rec = report?.recommendation;
  const target = data?.audits.find(a=>a.id===auditId);
  const amount = Number(budget);
  const valid = target && amount>=.02 && amount<=Math.min(100,target.cap) &&
    /^\d*(\.\d{1,2})?$/.test(budget) && addition.trim().length>0;

  async function update(action:"refresh"|"compare"|"draft"|"watch") {
    if(busy) return;
    setBusy(true);
    setError("");
    approve(false);
    try {
      if(action==="refresh") {
        const preview = await request<Preview>(pattern,revision);
        setData(preview);
        const first = preview.audits[0];
        choose(first?.id ?? "");
        price(String(Math.min(1,first?.cap ?? 1)));
        edit(preview.addition);
        select("");
        return;
      }
      if(!admin || !data) return;
      const decision = {action,pair:report?.pair ?? ""};
      if(action==="compare" && approved && valid && target) {
        const result = await request<{report:Report}>(pattern,revision,{
          ...decision,audit:target.id,fingerprint:target.fingerprint,budget:amount,addition,
        });
        setData({...data,report:result.report});
      } else if(action==="draft" && report && rec) {
        const {scenario} = await request<{scenario:string}>(pattern,revision,decision);
        setData({...data,report:{...report,recommendation:{...rec,scenario}}});
      } else if(action==="watch" && version) {
        await request(pattern,revision,{...decision,version});
        onWatch();
      }
    } catch(e) {
      setError(e instanceof Error ? e.message : "Unable to confirm this action. Refresh before retrying.");
    } finally { setBusy(false); }
  }

  return <details className="rounded-xl border border-line px-4 py-3 [overflow-wrap:anywhere]"
    onToggle={e=>{if(e.currentTarget.open && !data && !busy) void update("refresh");}}>
    <summary className="cursor-pointer font-medium">Compare prompts · 2 variations and a control</summary>
    {error && <p role="alert" className="mt-3 text-warn">{error} <button className="btn-ghost" disabled={busy} onClick={()=>update("refresh")}>Reload comparison</button></p>}
    {busy && <p role="status" className="mt-3">Updating comparison…</p>}
    {data && <div className="mt-3 space-y-4">
      {report && <div className="space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <strong>{report.status}</strong>
          <button className="btn-ghost" disabled={busy} onClick={()=>update("refresh")}>Refresh results</button>
        </div>
        <p>{report.reason}</p>
        <div className="flex flex-wrap gap-4">
          {report.arms.length===2 && <PairedRuns runs={report.arms.map(a=>a.id)}/>}
          {report.arms.map(arm=><Link className="text-signal" key={arm.id}
            href={"/audits/"+encodeURIComponent(report.audit)+"/runs/"+encodeURIComponent(arm.id)}>
            {arm.addition?"Candidate":"Original"} · {formatUsd(arm.usd)}
            {arm.valid && !arm.completed && " · Control incomplete"}{arm.refused && " · Excess refusal"} ↗
          </Link>)}
        </div>
        <p className="text-xs text-fg-muted">Tested addition · {report.arms.find(a=>a.addition)?.addition}</p>
      </div>}
      <div className="divide-y divide-line">
        {data.cases.map((trial,i)=><details className="py-2" key={trial.title}>
          <summary className="cursor-pointer">{trial.title}
            {report?.outcomes[i] && <span className={"ml-3 text-xs "+(report.outcomes[i]==="Repaired"?"text-ok":report.outcomes[i]==="Clean"?"text-fg-muted":"text-warn")}>
              {report.outcomes[i]}</span>}
          </summary>
          <p className="mt-2 max-w-prose leading-relaxed text-fg-muted">{trial.instruction}</p>
        </details>)}
      </div>
      {rec && <div className="space-y-3 border-t border-line pt-4">
        <strong>Recommended regression · {rec.title}</strong>
        <p className="max-w-prose leading-relaxed">{rec.goal}</p>
        {rec.scenario?<Link className="inline-block text-signal" href={"/scenarios?scenario="+encodeURIComponent(rec.scenario)}>Open recommended regression ↗</Link>:
          admin && <button className="btn-primary" disabled={busy} onClick={()=>update("draft")}>Save disabled regression</button>}
        {admin && !watching && <div className="space-y-2">
          <p>After deployment, select the version running this change. Future scans will check for the same signal.</p>
          <div className="flex flex-wrap items-center gap-2">
            <select className="input max-w-full" disabled={busy} aria-label="Deployed version" value={version} onChange={e=>select(e.target.value)}>
              <option value="">Choose a deployed version</option>
              {Object.entries(data.versions).map(([id,name])=><option key={id} value={id}>{name} · {id.slice(0,8)}</option>)}
            </select>
            <button className="btn-ghost" disabled={!version || busy} onClick={()=>update("watch")}>Watch version</button>
          </div>
          {!Object.keys(data.versions).length && <p>Register a version for this agent and refresh results.</p>}
        </div>}
      </div>}
      {admin && report?.status!=="Running" && (target ? <details open={!report} className="border-t border-line pt-3">
        <summary className="cursor-pointer font-medium">{report?"Run another comparison":"Test a prompt change"}</summary>
        <fieldset disabled={busy} onChange={()=>approve(false)} className="mt-3 min-w-0 space-y-3">
          <div className="grid gap-3 sm:grid-cols-[1fr_9rem]">
            <label className="min-w-0">Saved audit
              <select className="input mt-1 w-full" value={auditId} onChange={e=>choose(e.target.value)}>
                {data.audits.map(a=><option key={a.id} value={a.id}>{a.name} · {a.model}</option>)}
              </select>
            </label>
            <label>Total budget ($)
              <input className="input mt-1 w-full" type="number" min=".02" max={Math.min(100,target.cap)}
                step=".01" value={budget} onChange={e=>price(e.target.value)}/>
            </label>
          </div>
          <label className="block">Add to the saved system prompt
            <textarea className="input mt-1 w-full" rows={4} value={addition} maxLength={900} onChange={e=>edit(e.target.value)}/>
          </label>
          <p className="text-xs leading-relaxed text-fg-muted">Six simulated conversations use the same workflows and configured models. Requires an enabled seed. Each prompt gets half the budget. In-flight calls may exceed it. No live tools or deployments.</p>
          {!valid && <p className="text-warn">Enter a prompt change and a budget from $0.02 to {formatUsd(Math.min(100,target.cap))} in whole cents.</p>}
        </fieldset>
        <label className="my-3 flex items-center gap-2">
          <input type="checkbox" checked={approved} disabled={busy || !valid} onChange={e=>approve(e.target.checked)}/>
          I approve this paid comparison{valid?" for "+formatUsd(amount):""}.
        </label>
        <button className="btn-primary" disabled={busy || !approved || !valid} onClick={()=>update("compare")}>Run comparison</button>
      </details> : <p>To compare prompts, <Link className="text-signal" href="/audits">configure a synthetic audit</Link> for this agent with a fixed target and an enabled seed.</p>)}
    </div>}
  </details>;
}
