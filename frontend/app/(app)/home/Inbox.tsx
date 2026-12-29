"use client";

import { FocusPanel } from "@/app/components/FocusPanel";
import Link from "next/link";
import { useEffect, useState } from "react";
import { WorkflowPanel } from "@/app/components/WorkflowPanel";
import { IconChevron } from "@/app/components/icons";
import { useAdvancedMode } from "@/app/lib/advancedMode";
import type { InboxEntry, InboxEdit, InboxData } from "@/app/lib/inbox";
import { incidentDemo as demoCase } from "@/app/lib/incidentDemo";

const example: InboxData = {
  project: "sample", agents: 3,
  members: [{id:"sam", name:"Sam Lee"}, {id:"alex", name:"Alex Morgan"}],
  items: [
    {id:demoCase.id, agent:demoCase.agent, priority:"high", kind:"Incident",
      title:"Duplicate refunds after a timeout", action:"Try in Playground", href:demoCase.playground,
      detail:`${demoCase.id} · ${demoCase.count} traces match a lost receipt. Test the $${demoCase.amount} refund for ${demoCase.order}.`},
    {id:"gate", agent:demoCase.agent, priority:"high", kind:"Regression",
      title:"Check release "+demoCase.candidate, detail:"Compare the retry fix with the original behaviour.",
      action:"Verify a fix", href:demoCase.verify},
    {id:"judge", agent:"", priority:"medium", kind:"Judge",
      title:"Orion 2 agreement fell 18 points", detail:"Agreement with human reviewers dropped from 94% to 76%.",
      action:"Review drift", href:"/calibration?view=monitor&demo=1"},
    {id:"audit", agent:"travel-planner", priority:"medium", kind:"Audit",
      title:"Travel audit flagged privacy risks", detail:"Check which behaviours the judge flagged in the travel workflow.",
      action:"Review heatmap", href:"/audits?tab=overview&demo=1"},
  ].map((item,i)=>({...item, owner:i===1?"alex":"", revision:"", snoozedUntil:null, resolved:false,
    at:new Date(Date.UTC(2026,11,27,15-i)).toISOString()} as InboxEntry)),
};

const views = ["Open","Snoozed","Resolved"] as const;
function status(item: InboxEntry, now:number) {
  return item.resolved ? "Resolved" : item.snoozedUntil && Date.parse(item.snoozedUntil)>now ? "Snoozed" : "Open";
}
const date = (stamp:string) => new Date(stamp).toLocaleString("en-US",{month:"short",day:"numeric",hour:"numeric",minute:"2-digit",timeZone:"UTC"})+" UTC";
const tones = {high:"text-fail", medium:"text-warn", low:"text-fg-muted"};

export function Inbox({demo,metrics}: {demo:boolean; metrics:{traces:number;cost:number}|null}) {
  const [advanced] = useAdvancedMode();
  const [data,setData] = useState<InboxData|null>(demo?example:null);
  const [view,setView] = useState<typeof views[number]>("Open");
  const [kind,setKind] = useState("");
  const [expanded,setExpanded] = useState("");
  const [now,setNow] = useState(0);
  const [refresh,reload] = useState(0);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  const [message,setMessage] = useState("");

  useEffect(()=>{
    if(demo) return;
    const controller = new AbortController();
    fetch("/api/inbox",{cache:"no-store",signal:controller.signal})
      .then(async r=>{
        if (!r.ok) throw Error();
        const value: InboxData = await r.json();
        if (!controller.signal.aborted) {setNow(Date.now());setData(value);}
      }).catch(()=>{if(!controller.signal.aborted)setError("Could not load the inbox.");});
    return ()=>controller.abort();
  },[demo,refresh]);

  useEffect(()=>{
    const timer=setInterval(()=>setNow(Date.now()),30000);
    return ()=>clearInterval(timer);
  },[]);

  async function change(row:InboxEntry, action:InboxEdit["action"], value="") {
    if (!data || busy) return;
    setBusy(true);
    setMessage("");
    const stamp=Date.now();
    try {
      if (demo) {
        const patch=action==="assign"?{owner:value}:action==="snooze"?{snoozedUntil:value==="0"?null:new Date(stamp+86400000).toISOString()}
          :{resolved:action==="resolve",snoozedUntil:null};
        setData({...data,items:data.items.map(i=>i.id===row.id?{...i,...patch}:i)});
      } else {
        const body:InboxEdit={project:data.project,id:row.id,revision:row.revision,action,value};
        const response=await fetch("/api/inbox",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
        if(response.status===409) {setError("This item or workspace changed. Reload before trying again.");return;}
        if(!response.ok) throw Error();
        const result:InboxData=await response.json();
        if(result.project!==data.project) throw Error();
        setData(result);
      }
      setNow(stamp);
      if(action!=="assign") setExpanded("");
      setMessage(action==="assign"?"Owner updated.":action==="resolve"?"Resolved in this inbox.":action==="snooze"&&value==="24"?"Snoozed for 24 hours.":"Moved to Open.");
    } catch {setError("Update not confirmed. Reload to check the latest status.");}
    finally {setBusy(false);}
  }

  if(error) return <p role="alert" className="card p-5 text-sm">{error} <button className="btn-ghost" onClick={()=>{
    setError("");setData(null);setExpanded("");setKind("");reload(n=>n+1);
  }}>Reload inbox</button></p>;
  if(!data) return <p role="status" className="card p-5 text-sm">Loading inbox…</p>;

  const filtered=data.items.filter(i=>!advanced||!kind||i.kind===kind);
  const rows=filtered.filter(i=>status(i,now)===view);
  const urgent=data.items.filter(i=>status(i,now)==="Open" && i.priority==="high").length;
  const stats=[
    ["Registered agents",data.agents],
    ["Traces · 7 days",metrics?.traces.toLocaleString("en-US")??"—"],
    ["Reported cost · 7 days",metrics?.traces && metrics.cost>0 ? "$"+metrics.cost.toFixed(2):"—"],
    ["High priority",urgent],
  ];
  return <div className="space-y-5 text-sm">
    {advanced && <dl className="grid grid-cols-2 gap-y-5 rounded-xl border border-line bg-ink-800/50 py-5 sm:grid-cols-4">
      {stats.map(([title,value],i)=><div key={title} className={"px-4 sm:px-6 "+(i%2?"border-l border-line":i?"sm:border-l sm:border-line":"")}>
        <dt className="text-xs text-fg-muted">{title}</dt>
        <dd className={"mt-1 break-words font-display text-2xl font-semibold tabular-nums "+(i===3&&urgent?"text-fail":"")}>{value}</dd>
      </div>)}
    </dl>}
    {advanced && !metrics && <p className="text-fg-muted">Usage metrics unavailable. Inbox items are still available.</p>}
    <WorkflowPanel title="Inbox" description={advanced ? undefined : urgent
      ? urgent + (urgent===1?" high-priority item needs attention.":" high-priority items need attention.")
      : "No high-priority items open."} action={advanced && <select aria-label="Filter by source" className="input sm:w-48" value={kind} onChange={e=>setKind(e.target.value)}>
      <option value="">All sources</option>
      {Array.from(new Set([...data.items.map(i=>i.kind),...(kind?[kind]:[])])).sort().map(k=><option key={k}>{k}</option>)}
    </select>}>
      <nav className="workspace-tabs" aria-label="Inbox views">
        {views.map(v=><button key={v} type="button" aria-pressed={view===v} onClick={()=>{setView(v);setExpanded("");setMessage("");}}>
          {v} <span className="ml-2 text-xs tabular-nums text-fg-muted">{filtered.filter(i=>status(i,now)===v).length}</span>
        </button>)}
      </nav>
      {!expanded && <p role="status" className="mt-3 text-xs text-signal empty:hidden">{message}</p>}
      {!rows.length && <div className="py-8 text-center text-fg-muted">
        <p>{view==="Open"?"No open items in this view.":"No "+view.toLowerCase()+" items in this view."}</p>
        {!demo && !data.agents && <Link className="btn-primary mt-3" href="/setup">Connect an agent →</Link>}
      </div>}
      <ul className="divide-y divide-line">{rows.map((item,i)=>{
        const open=expanded===item.id;
        const owner=data.members.find(m=>m.id===item.owner);
        return <li key={item.id} className="py-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <button type="button" aria-expanded={open} aria-label={"Manage "+item.title} aria-haspopup="dialog" onClick={()=>{setMessage("");setExpanded(open?"":item.id)}}
              className="group flex min-w-0 flex-1 basis-72 items-start gap-3 text-left">
              <IconChevron aria-hidden className={"mt-1 size-4 shrink-0 text-fg-muted "+(open?"rotate-90":"")}/>
              <span className="min-w-0 [overflow-wrap:anywhere]">
                <span className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-fg-muted">
                  <span className={"font-medium capitalize "+tones[item.priority]}>{item.priority}</span>
                  <span>{item.kind}</span>{item.agent && <span>{item.agent}</span>}
                  {owner && <span>Owner · {owner.name}</span>}
                  {advanced && <span>{date(item.at)}</span>}
                </span>
                <span className="mt-1 block font-semibold group-hover:text-signal">{item.title}</span>
                {(advanced||(!i && view==="Open")) && <span className="mt-1 block text-fg-muted">{item.detail}</span>}
                {view==="Snoozed" && item.snoozedUntil && <span className="mt-1 block text-xs text-fg-muted">Until {date(item.snoozedUntil)}</span>}
              </span>
            </button>
            {(advanced || (!i && view==="Open")) && <Link prefetch={false} href={item.href} className={"ml-auto "+(!i&&view==="Open"?"btn-primary":"text-signal hover:underline")}>{item.action} →</Link>}
          </div>
          {open && <FocusPanel title={item.title} close={()=>setExpanded("")}>
            <div className="mb-6 space-y-3 [overflow-wrap:anywhere]">
              <p className="text-xs text-fg-muted">{[item.kind,item.agent].filter(Boolean).join(" · ")}</p>
              <p className="text-sm">{item.detail}</p>
              <Link prefetch={false} href={item.href} className="btn-primary">{item.action} →</Link>
            </div>
            <fieldset disabled={busy} className="flex min-w-0 flex-wrap items-center gap-3 border-t border-line pt-5">
              <label className="flex min-w-0 items-center gap-2">Owner
                <select className="input min-w-0 sm:w-48" value={owner?.id??""} onChange={e=>change(item,"assign",e.target.value)}>
                  <option value="">Unassigned</option>
                  {data.members.map(m=><option key={m.id} value={m.id}>{m.name}</option>)}
                </select>
              </label>
              {!item.resolved && <button type="button" className="btn-ghost" onClick={()=>change(item,"snooze",view==="Snoozed"?"0":"24")}>{view==="Snoozed"?"Unsnooze":"Snooze 24 hours"}</button>}
              <button type="button" className="btn-ghost" onClick={()=>change(item,item.resolved?"reopen":"resolve")}>{item.resolved?"Reopen":"Resolve in inbox"}</button>
              <p className="w-full text-xs text-fg-muted">These changes only organize the inbox. Original checks and incidents stay unchanged.</p>
            </fieldset>
            <p role="status" className="mt-3 text-xs text-signal">{message}</p>
          </FocusPanel>}
        </li>;
      })}</ul>
    </WorkflowPanel>
    {advanced && <div className="flex flex-wrap gap-5 text-fg-muted">
      <Link href={demo?demoCase.workspace:"/reliability"} className="hover:text-signal">Agent health →</Link>
      <Link href={demo?demoCase.autopilot:"/trends"} className="hover:text-signal">{demo?"Review Autopilot":"Trends"} →</Link>
      <Link href={demo?demoCase.guide:"/guide"} className="hover:text-signal">Guided workflows →</Link>
    </div>}
  </div>;
}
