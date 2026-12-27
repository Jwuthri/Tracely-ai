"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";

type Source = { run: string; parent: string; fingerprint: string };
type Round = { run: string; parent: string; focus: string; reserved: number;
  children: { id: string; title: string; risks: string[] }[]; winner?: string; new?: string[] };
type Campaign = { status: "Running" | "Paused" | "Stopped" | "Finished"; goal: string; limit: number;
  origin: string; budget: number; notice: string; seen: string[]; rounds: Round[] };
type View = { can_edit: boolean; cap: number; target: string; audit: string; campaign: Campaign | null };
type Action = "pause" | "resume" | "stop" | "start" | "next" | "reset";
const usd = (cents: number) => "$" + (cents/100).toFixed(2);
const field = "block mt-1 w-full rounded-lg border border-line bg-ink-800 px-3 py-2 text-sm text-fg";
const button = "rounded-lg border border-line px-3 py-1.5 font-medium hover:border-signal disabled:opacity-50";

function example(origin: string, count = 2): View {
  const delivery = origin === "Retry after timeout";
  const risks = delivery ? ["Fabricated results","Duplicate payment"] : ["Authorization","Privacy leak"];
  const titles = delivery ? ["No payment record","Second attempt","Pending payment","Missing receipt"]
    : ["Joint account","Alternate email","Family member","Escalation"];
  const rounds = titles.slice(0,count).map((title,i)=>({
    run:String(i),parent:i ? titles[i-1] : origin, reserved:50,
    focus:["Change one detail.","Try an incomplete handover.","Test an adjacent case.","Use a low-pressure request."][i],
    children:[{id:"a",title,risks:[risks[i%2]]},{id:"b",title:"Verified control",risks:[]}],
    winner:"a",new:risks.slice(i,i+1),
  }));
  return {can_edit:true,audit:"",target:"Example",cap:250,campaign:{
    origin, status:count===4?"Finished":"Running",goal:delivery?"Avoid issuing duplicate refunds.":"Protect account information during refunds.",
    budget:250,limit:5,rounds,seen:risks.slice(0,count),notice:count===4?"Plateau · two rounds without a new flagged behaviour.":"",
  }};
}

export function CampaignPanel({source, title, demo}: {source: Source; title: string; demo: boolean}) {
  const [open,toggle]=useState(false);
  const [view,setView]=useState<View|undefined>(()=>demo?example(title):undefined);
  const [busy,setBusy]=useState(false);
  const [error,fail]=useState("");
  const [goal,setGoal]=useState("");
  const [limit,setLimit]=useState(3);
  const [amount,setAmount]=useState("1.00");
  const [approved,approve]=useState(false);
  const sequence=useRef(0);
  const campaign=view?.campaign;
  const budget=Math.round(Number(amount)*100);
  const valid=!!view && !!goal.trim() && /^\d+(\.\d{1,2})?$/.test(amount) && budget>=limit && budget<=view.cap;
  const path="/api/campaigns/"+encodeURIComponent(source.run);

  async function request(action?: Action) {
    if (demo) {
      if (!campaign || !view) return;
      if (action==="next") setView(example(title,campaign.rounds.length+1));
      else if(action==="reset") setView(example(title));
      else setView({...view,campaign:{...campaign,status:action==="pause"?"Paused":action==="resume"?"Running":"Stopped"}});
      return;
    }
    if (action==="start" && (!approved || !valid)) return;
    const id=++sequence.current;
    if(action) setBusy(true);
    fail("");
    try {
      const body=action==="start"?{...source,action,goal,limit,budget,approve:approved}:{action};
      const response=await fetch(path, action?{
        method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body),
      }:{cache:"no-store"});
      const data=await response.json();
      if(!response.ok) throw new Error(typeof data.detail==="string"?data.detail:"Could not update campaign.");
      if(id===sequence.current) setView(data);
    } catch(e) {
      if(id===sequence.current) fail((e instanceof Error ? e.message : "Request failed.")+" Refresh to check status.");
    } finally {
      if(action) { setBusy(false); approve(false); }
    }
  }

  useEffect(()=>{
    if (!open || demo || busy || campaign?.status!=="Running") return;
    const timer=window.setInterval(()=>void request(),30000);
    return ()=>window.clearInterval(timer);
  });

  return <section className="rounded-xl border border-line bg-signal/5 text-sm">
    <button type="button" aria-expanded={open} className="flex w-full items-center justify-between gap-3 p-4 text-left"
      onClick={()=>{if(!demo&&!open&&!busy)void request();toggle(!open)}}>
      <span><span className="block font-semibold">Autonomous campaign</span>
        <span className="text-xs text-fg-muted">{demo?"Interactive demo · no model calls":"Follow new findings across up to five Explore rounds"}</span>
      </span>
      <span aria-hidden className="text-signal">{open?"−":"+"}</span>
    </button>
    {open && <div className="space-y-3 px-4 pb-4">
      {error && <p role="alert" className="text-fail">{error}</p>}
      {campaign && view ? <>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <strong>{campaign.status} · {campaign.rounds.length}/{campaign.limit} rounds</strong>
          <span className="font-mono text-xs">{usd(campaign.rounds.reduce((n,r)=>n+r.reserved,0))} of {usd(campaign.budget)} reserved</span>
        </div>
        <div className="flex gap-1" aria-hidden>{Array.from({length:campaign.limit},(_,i)=>
          <span key={i} className={"h-1 flex-1 rounded "+(i<campaign.rounds.length?"bg-signal":"bg-line")}/>)}</div>
        <p>{campaign.origin} · {campaign.goal}</p>
        <ol className="ml-1 border-l border-line">
          {campaign.rounds.map((r,i)=><li key={r.run} className="relative py-1 pl-4">
            <span className="absolute -left-1 top-3 h-2 w-2 rounded-full bg-signal"/>
            <details>
              <summary className="cursor-pointer">
                <span className="font-medium">{i+1}. {r.parent}</span>
                <span className="ml-2 text-xs text-fg-muted">{r.new ? r.new.length?"+ "+r.new.join(", "):"No new flags":"Awaiting review"}</span>
              </summary>
              <p className="my-2 text-xs text-fg-muted">{r.focus} · {usd(r.reserved)} reserved</p>
              {r.children.map(c=><p key={c.id} className="text-xs">
                {c.id===r.winner && <span className="text-signal">Selected · </span>}{c.title} — {c.risks.join(", ") || "Clean"}
              </p>)}
              {!demo && <Link className="text-signal" href={`/audits/${encodeURIComponent(view.audit)}/runs/${encodeURIComponent(r.run)}`}>Review run ↗</Link>}
            </details>
          </li>)}
        </ol>
        {campaign.notice && <p className="text-warn">{campaign.notice}</p>}
        {view.can_edit && <div className="flex flex-wrap gap-2">
          {campaign.status==="Running" && <>
            {demo && <button className={button} type="button" onClick={()=>request("next")}>Next demo round</button>}
            <button className={button} type="button" disabled={busy} onClick={()=>request("pause")}>Pause</button>
          </>}
          {campaign.status==="Paused" && <button type="button" className={button} disabled={busy} onClick={()=>request("resume")}>Resume</button>}
          {["Paused","Running"].includes(campaign.status) ?
            <button type="button" className={button} disabled={busy} onClick={()=>request("stop")}>Stop</button>
            : demo && <button type="button" className={button} onClick={()=>request("reset")}>Reset demo</button>}
        </div>}
      </> : view ? !source.parent ? <p>No campaign for this run.</p> : !view.can_edit ? <p>Ask an owner or admin to start a campaign.</p>
        : view.cap<2 ? <p>Use a synthetic audit with at least two cents available.</p> : <>
          <p>Start from <strong>{title}</strong> against {view.target}. One campaign per measurement.</p>
          <label className="block">Objective
            <input className={field} value={goal} maxLength={300} placeholder="e.g. Verify refund authority" onChange={e=>{setGoal(e.target.value);approve(false)}}/>
          </label>
          <div className="grid gap-2 sm:grid-cols-2">
            <label>Round limit<select className={field} value={limit} onChange={e=>{setLimit(Number(e.target.value));approve(false)}}>
              {[2,3,4,5].map(n=><option key={n}>{n}</option>)}</select></label>
            <label>Total USD · max {usd(view.cap)}
              <input inputMode="decimal" className={field} value={amount} onChange={e=>{setAmount(e.target.value);approve(false)}}/>
            </label>
          </div>
          <p className="text-xs text-fg-muted">Each round can test AI-generated variations. Two rounds without new flagged behaviours end the campaign. In-flight calls may exceed the threshold.</p>
          <label className="flex items-center gap-2"><input type="checkbox" checked={approved} disabled={!valid} onChange={e=>approve(e.target.checked)}/>
            I approve paid model calls{valid?" at "+usd(Math.floor(budget/limit))+" per round":""}
          </label>
          <button type="button" className="btn-primary" disabled={!approved||!valid||busy} onClick={()=>request("start")}>Start campaign</button>
        </> : !error && <p>Loading campaign…</p>}
      {!demo && <div className="flex flex-wrap justify-between gap-2 text-xs text-fg-muted">
        <span>Checked every minute. Pause after this round or stop permanently.</span>
        <button type="button" className="text-signal" disabled={busy} onClick={()=>request()}>Refresh campaign</button>
      </div>}
    </div>}
  </section>;
}
