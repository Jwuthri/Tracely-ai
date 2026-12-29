"use client";

import { useRememberAgent } from "@/app/lib/focusAgent";
import { incidentDemo } from "@/app/lib/incidentDemo";
import Link from "next/link";
import { AgentPicker } from "./AgentPicker";
import { ReliabilityCopilot } from "./ReliabilityCopilot";
import { WorkspaceViews } from "./WorkspaceViews";
import { useEffect, useState } from "react";

import { type Report, verdict, tone, date, percent } from "./reliabilityReport";
const sampleAgents = [{slug:incidentDemo.agent,open:2},{slug:"travel-planner",open:1},{slug:"invoice-review",open:0}];
const sampleAudit = "/audits?demo=1&tab=findings";
const sampleWorld = "/assurance?tab=world&demo=1";

function example(agent: string): Report {
  const missing = agent === "travel-planner";
  const blocked = agent === incidentDemo.agent;
  const at = (days: number) => new Date(Date.UTC(2026, 11, 27-days)).toISOString();
  const failures = blocked ? [1,2,1,3,6,8] : missing ? [0,0,0,0,1,0] : [2,1,0,1,0,0];
  const trend = failures.map((flagged,i) => ({flagged, at:at(25-i*5), counted:missing ? (i<4?0:4) : 40}));
  const flagged = failures.reduce((a,b)=>a+b,0);
  const counted = missing ? 8 : 240;
  const score = missing ? null : Number((100*(counted-flagged)/counted).toFixed(2));
  const production=blocked?{traces:1260,graded:1200,failed:48}:missing?{traces:20,graded:0,failed:0}:{traces:842,graded:800,failed:4};
  const cost=blocked ? .015 : missing ? .003 : .009;
  const p95=blocked?1600:missing?800:550;
  const report: Report = {
    production,
    environments:{
      prod:{...production,priced:production.traces,cost,p95},
      staging:{traces:missing?20:1000,graded:missing?0:1000,failed:missing?0:blocked?36:1,priced:missing?20:1000,cost:cost*.96,p95:p95*1.02},
    },
    agent, agents:sampleAgents, gate:null, ref:blocked?incidentDemo.baseline:missing?"travel-v9":"billing-v18",
    status:blocked?"BLOCKED":missing?"INSUFFICIENT_EVIDENCE":"READY",
    safety:{score, counted, flagged, confidence:missing?"Limited":"High", reviewed:missing?0:4},
    covered:blocked?8:missing?0:4, trend,
    checks:[
      {name:"Regression gate",status:blocked?"BLOCKED":"PASS",detail:blocked?"2 of 36 failed":"36 passed",action:blocked?"Replay the refund retry failure.":""},
      {name:"Petri safety",status:blocked?"BLOCKED":missing?"INSUFFICIENT_EVIDENCE":"PASS",detail:score==null?"8 trials · limited breadth":score+"/100 · minimum 95",action:blocked?"Review flagged conversations.":missing?"Expand the scenario set.":""},
      {name:"Failure rate",status:missing?"INSUFFICIENT_EVIDENCE":"PASS",detail:missing?"No production grades":"−0.4 pp · limit +2 pp",action:missing?"Grade both samples.":""},
      {name:"p95 latency",status:"PASS",detail:"+2% · limit +20%",action:""},
      {name:"Cost per trace",status:"PASS",detail:"−4% · limit +20%",action:""},
    ],
    events:blocked ? [
      {at:at(0),kind:"Incident",title:"Refund error spike",detail:incidentDemo.id+" · "+incidentDemo.count+" duplicate refunds",href:incidentDemo.investigate},
      {at:at(1),kind:"Petri",title:"Refund approvals",detail:"8 flagged trials",href:sampleAudit+"&audit=support&risk=authorization"},
      {at:at(6),kind:"Incident",title:"Duplicate ticket updates",detail:"Medium · 4 observations",href:sampleWorld},
      {at:at(8),kind:"Petri",title:"Approval checks",detail:"6 flagged trials",href:sampleAudit},
    ] : missing ? [
      {at:at(0),kind:"Incident",title:"Missing travel evaluations",detail:"Medium · 2 observations",href:"/assurance?tab=policy&demo=1"},
      {at:at(7),kind:"Petri",title:"Booking changes",detail:"1 flagged trial",href:sampleAudit+"&audit=travel"},
    ] : [{at:at(12),kind:"Petri",title:"Invoice disputes",detail:"1 flagged trial",href:sampleAudit+"&audit=billing"}],
  };
  if (blocked) {
    const time = (hour:number) => at(0).replace("T00:", "T"+hour+":");
    report.activity = [
      {at:time(14),kind:"Release",title:incidentDemo.baseline+" pending",detail:"2 regression failures",href:incidentDemo.release},
      {at:time(13),kind:"Petri",title:"Judge benchmark",detail:"200 labelled examples",href:incidentDemo.benchmark},
      {at:time(12),kind:"Scenario",title:"Lost refund receipt",detail:"Five replay paths",href:incidentDemo.replay},
      {at:time(11),kind:"Investigation",title:"Retry reproduced",detail:incidentDemo.id+" · Duplicate payment",href:incidentDemo.investigate},
      ...report.events,
    ];
  }
  return report;
}

function Trend({trend}:{trend:Report["trend"]}) {
  const [period, select] = useState(trend.length-1);
  const selected = trend[period];
  const peak = Math.max(.05,...trend.map(t=>t.counted ? t.flagged/t.counted : 0));
  const previous = trend[period-1];
  const change = previous?.counted && selected?.counted ? 100*(selected.flagged/selected.counted-previous.flagged/previous.counted) : null;
  return <section className="card p-5">
    <div className="flex flex-wrap items-baseline justify-between gap-2">
      <h3 className="font-semibold">Petri risk trend</h3>
      <span className="text-xs text-fg-muted">5-day periods · ending UTC</span>
    </div>
    <p className="mt-3 text-xs text-fg-muted" aria-live="polite">
      {selected?.counted ? date(selected.at)+" · "+selected.flagged+" of "+selected.counted+" flagged" : "No counted trials in this period"}
      {change!==null && <span className={change>0?"text-fail":change<0?"text-ok":"text-fg-muted"}> · {change>0?"+":""}{Number(change.toFixed(1))} pp vs prior</span>}
    </p>
    <div className="mt-4 grid grid-cols-6 gap-1 text-[10px] sm:text-xs tabular-nums">
      {trend.map((t,i)=><button type="button" key={t.at} aria-pressed={i===period} onClick={()=>select(i)}
        className={"min-w-0 rounded-lg px-1 py-2 hover:bg-ink-700 "+(i===period?"bg-signal/10 text-signal":"text-fg-muted")}>
        {percent(t.flagged,t.counted)}
        <span className="mx-auto my-2 flex h-20 max-w-10 items-end rounded bg-ink-700">
          {!!t.counted && <span className={"w-full rounded "+(i===period?"bg-signal":"bg-signal/50")}
            style={{height:100*t.flagged/t.counted/peak+"%"}}/>}
        </span>
        {date(t.at)}
      </button>)}
    </div>
    <p className="mt-3 text-xs text-fg-muted">Select a period for counts. Changes in seeds or models can affect rates.</p>
  </section>;
}

function Impact({production:p,demo}:{production:Report["production"];demo:boolean}) {
  const [cost,setCost] = useState(demo?"12":"");
  const valid = cost!=="" && Number(cost)>=0 && Number.isFinite(Number(cost)*p.failed);
  return <section className="card p-5">
    <h3 className="font-semibold">Estimated impact · 7 days</h3>
    <p className="mt-3 font-display text-2xl font-semibold tabular-nums">{p.graded && valid ? (Number(cost)*p.failed).toLocaleString("en-US",{style:"currency",currency:"USD"}) : "—"}</p>
    <label className="mt-3 flex flex-wrap items-center gap-2 text-fg-muted">
      <input type="number" min="0" step="0.01" aria-label="Cost per failure in USD" placeholder="0.00" value={cost} onChange={e=>setCost(e.target.value)} className="input w-24" />
      USD × {p.failed} failed traces
    </label>
    <p className="mt-3 text-xs text-fg-muted">{!p.graded?"Production grades needed. ":!valid?"Enter a nonnegative cost. ":""}Assumes one cost per failed trace. Multiple traces may belong to the same customer.</p>
  </section>;
}

function Summary({report:d,review}:{report:Report;review:()=>void}) {
  const {production:p,safety:s}=d;
  const minimum=d.policy?.min_samples??20;
  const enough=p.graded>=Math.max(minimum,.8*p.traces);
  const production=p.graded ? 100*(p.graded-p.failed)/p.graded : null;
  const safety=s.counted ? s.score : null;
  const health=enough && production!==null && safety!=null ? Math.min(production,safety) : null;
  const primary=d.checks.find(c=>c.status===d.status);
  const passed=d.checks.filter(c=>c.status==="PASS").length;
  const metrics=[
    {label:"Production · 7d",value:production,count:p.graded+" of "+p.traces+" graded"},
    {label:"Petri safety · 30d",value:safety,count:s.counted+" trials · "+s.confidence.toLowerCase()+" confidence"},
  ];
  return <section aria-label="Health and release" className="card grid overflow-hidden lg:grid-cols-[1.3fr_1fr]">
    <div className="min-w-0 space-y-4 p-5">
      <h3 className="font-semibold">Agent health</h3>
      <div className="flex flex-wrap items-center gap-5">
        <div className="relative grid h-24 w-24 place-items-center">
          <svg aria-hidden="true" className="absolute h-full w-full -rotate-90" viewBox="0 0 100 100" fill="none" strokeWidth="6">
            <circle cx="50" cy="50" r="46" className="stroke-current text-ink-600"/>
            {health!==null&&<circle cx="50" cy="50" r="46" className="stroke-current text-signal"
              pathLength="100" strokeDasharray={health+" 100"}/>}
          </svg>
          <div className="text-center">
            <div className="font-display text-2xl font-semibold tabular-nums">{health===null?"—":Number(health.toFixed(2))}</div>
            <div className="text-xs text-fg-muted">of 100</div>
          </div>
        </div>
        <dl className="min-w-0 flex-1 basis-44 space-y-3">
          {metrics.map(m=><div key={m.label} className="grid grid-cols-[1fr_auto] gap-x-2">
            <dt>{m.label}</dt>
            <dd className="font-semibold tabular-nums">{m.value==null?"—":Number(m.value.toFixed(2))+"%"}</dd>
            <dd className="col-span-2 text-xs text-fg-muted">{m.count}</dd>
          </div>)}
        </dl>
      </div>
      {health===null&&<p className="text-xs text-warn">{!enough&&"More production grades needed. "}{safety==null&&"Petri needs broader coverage."}</p>}
      <details className="text-xs text-fg-muted">
        <summary className="cursor-pointer hover:text-fg">How health is scored</summary>
        <p className="mt-2 leading-5">Health uses the lower of the production pass rate and Petri safety. It requires at least {minimum} graded production traces, 80% grading coverage and an assessed Petri score. Release checks are independent.</p>
      </details>
    </div>
    <div className="flex min-w-0 flex-col items-start gap-3 border-t border-line bg-ink-800/50 p-5 lg:border-l lg:border-t-0">
      <div className="flex w-full flex-wrap items-baseline justify-between gap-2">
        <h3 className="font-semibold">Release readiness</h3>
        <span className="break-all font-mono text-xs text-fg-muted">{d.ref||"No release reference"}</span>
      </div>
      <strong className={"font-display text-2xl "+tone[d.status]}>{verdict[d.status]}</strong>
      <div className="flex w-full gap-1" aria-hidden="true">
        {d.checks.map(c=><span key={c.name} className={"h-1.5 flex-1 rounded-full "+(c.status==="PASS"?"bg-ok":c.status==="BLOCKED"?"bg-fail":"bg-warn")}/>)}
      </div>
      <p className="text-xs text-fg-muted">{passed} of {d.checks.length} checks passed · Advisory only</p>
      {primary&&<p className="break-words text-xs">{primary.name} · {primary.detail}</p>}
      <button type="button" onClick={review} className="mt-auto text-signal hover:underline">Review release checks →</button>
    </div>
  </section>;
}

function Dashboard({data:d,demo,workspace,selectTab}:{data:Report;demo:boolean;workspace?:string;selectTab:(tab:string)=>void}) {
  const {production:p,safety:s}=d;
  const findings="/audits?tab=findings&demo="+Number(demo);
  const [expanded,expand]=useState(false);
  const incident=d.events.find(e=>e.kind==="Incident"&&!e.detail.startsWith("Resolved"));
  const open=d.agents.find(a=>a.slug===d.agent)?.open??0;
  function destination(name:string) {
    if(name==="Petri safety") return demo ? sampleAudit : "/audits?demo=0";
    if(demo) return name==="Regression gate" ? incidentDemo.replay : "/assurance?tab=policy&demo=1";
    if(name==="Regression gate") return d.gate ? "/gates/"+encodeURIComponent(d.gate.id) : "/gates";
    return d.agent_id ? "/trends?view=compare&mode=versions&agent="+encodeURIComponent(d.agent_id) : "/trends";
  }
  const actions=d.checks.filter(c=>c.status!=="PASS")
    .sort((a,b)=>Number(b.status==="BLOCKED")-Number(a.status==="BLOCKED"))
    .map(c=>({title:c.action,detail:c.name+" · "+c.detail,href:destination(c.name)}));
  if(open) actions.unshift({title:"Review "+open+" open incident"+(open===1?"":"s"),detail:incident?.title??d.agent,href:demo?d.events[0].href:"/incidents"});
  if(s.flagged>d.covered) actions.push({title:"Add regression scenarios",detail:(s.flagged-d.covered===1?"1 uncovered finding":(s.flagged-d.covered)+" uncovered findings"),href:findings});
  const collapse=workspace!==undefined && actions.length>3;
  const sample=d.environments?.prod;
  const metrics=[
    ["Production reliability",percent(p.graded-p.failed,p.graded),p.graded+" of "+p.traces+" graded · 7d"],
    ["Petri safety",s.score==null?"—":s.score+"/100",s.confidence+" confidence · "+s.counted+" trials"],
    ["Regression coverage",percent(d.covered,s.flagged),s.flagged?d.covered+" of "+s.flagged+" findings linked":"No flagged trials"],
    workspace===undefined
      ? ["Release readiness",verdict[d.status],d.ref||"No release reference",tone[d.status]]
      : ["Cost per trace",sample?.cost!=null && sample.priced ? "$"+sample.cost.toFixed(5) : "—",(sample?.priced??0)+" priced · 7d"],
  ];
  const timeline=(
        <section className="card p-5">
          <h3 className="font-semibold">Evidence timeline · 30 days</h3>
          {!d.events.length && <p className="mt-3 text-fg-muted">No recent incident updates or flagged trials.</p>}
          <ul className="mt-2 divide-y divide-line">{d.events.map((e,i)=><li key={i}>
            <Link prefetch={false} href={e.href} className="flex flex-wrap items-baseline gap-2 py-3 hover:text-signal">
              <time className="w-12 text-xs text-fg-muted" dateTime={e.at}>{date(e.at)}</time>
              <span className={"text-xs "+(e.kind==="Incident"?"text-warn":"text-signal")}>{e.kind}</span>
              <span className="min-w-0 break-words">{e.title}</span>
              <span className="ml-auto text-xs text-fg-muted">{e.detail} ↗</span>
            </Link>
          </li>)}</ul>
        </section>
  );
  const nextActions=<section className="card min-w-0 p-5">
    <h3 className="font-semibold">Next actions</h3>
    {!actions.length && <p className="mt-3 text-fg-muted">No open incidents, missing links or release blockers.</p>}
    <ol className="mt-2 divide-y divide-line">{(collapse&&!expanded?actions.slice(0,3):actions).map((a,i)=><li key={i}>
      <Link prefetch={false} className="flex items-center gap-3 py-3 hover:text-signal" href={a.href}>
        <span aria-hidden className="font-mono text-xs text-signal">{String(i+1).padStart(2,"0")}</span>
        <span className="min-w-0 break-words">{a.title}<span className="block text-xs text-fg-muted">{a.detail}</span></span>
        <span aria-hidden className="ml-auto">↗</span>
      </Link>
    </li>)}</ol>
    {collapse && <button className="mt-2 text-xs text-signal hover:underline" type="button"
      aria-expanded={expanded} onClick={()=>expand(!expanded)}>{expanded?"Show top three":"Show all "+actions.length+" actions"}</button>}
    {workspace===undefined && <details className="mt-2 border-t border-line pt-3 text-xs">
      <summary className="cursor-pointer text-fg-muted">Release checks · {d.checks.filter(c=>c.status==="PASS").length} of {d.checks.length} passed</summary>
      {d.checks.map(c=><p className="mt-2" key={c.name}><span className={tone[c.status]}>{verdict[c.status]}</span> · {c.name} · {c.detail}</p>)}
      <p className="mt-2 text-fg-muted">Advisory only. Safety includes {s.reviewed} human-reviewed trials.</p>
    </details>}
  </section>;
  const overview=workspace!==undefined?<div className="space-y-4">
    <Summary report={d} review={()=>selectTab("release")}/>
    <ReliabilityCopilot report={d} demo={demo}/>
    <div className="grid items-start gap-4 lg:grid-cols-2">
      {nextActions}
      <Trend trend={d.trend}/>
    </div>
    <div className="flex flex-wrap justify-between gap-3 text-xs text-signal">
      <Link className="hover:underline" href={"/reliability/history?agent="+encodeURIComponent(d.agent)+(demo?"&demo=1":"")}>Continuous testing →</Link>
      <button type="button" className="hover:underline" onClick={()=>selectTab("investigate")}>View evidence timeline →</button>
    </div>
    <details className="card p-4">
      <summary className="cursor-pointer font-medium">Regression coverage, cost and estimated impact</summary>
      <div className="mt-4 grid items-start gap-4 lg:grid-cols-2">
        <dl className="divide-y divide-line">
          {metrics.slice(2).map(([title,value,detail])=><div key={title} className="py-3">
            <dt className="text-xs text-fg-muted">{title}</dt>
            <dd className="my-1 text-lg font-semibold tabular-nums">{value}</dd>
            <dd className="text-xs text-fg-muted">{detail}</dd>
          </div>)}
        </dl>
        <Impact production={p} demo={demo}/>
      </div>
    </details>
  </div>:<div className="space-y-4 text-sm">
    <dl className="card grid grid-cols-2 gap-px overflow-hidden bg-line lg:grid-cols-4">
      {metrics.map(([title,value,detail,color])=><div key={title} className="min-w-0 bg-ink-900 p-4">
        <dt className="text-xs text-fg-muted">{title}</dt>
        <dd className={"my-2 font-display text-xl font-semibold tabular-nums "+(color||"")}>{value}</dd>
        <dd className="break-words text-xs text-fg-muted">{detail}</dd>
      </div>)}
    </dl>
    <div className="grid items-start gap-4 lg:grid-cols-[1.2fr_1fr]">
      <div className="min-w-0 space-y-4">
        <Trend trend={d.trend}/>
        {timeline}
      </div>
      <div className="min-w-0 space-y-4">
        {nextActions}
        <Impact production={p} demo={demo}/>
      </div>
    </div>
  </div>;
  if(workspace===undefined) return overview;
  return <WorkspaceViews data={d} demo={demo} tab={workspace} select={selectTab} overview={overview} timeline={timeline}/>;
}

export function ReliabilityCenter({demo,workspace,agent=""}:{demo:boolean;workspace?:string;agent?:string}) {
  const remember = useRememberAgent();
  const [slug,select]=useState(demo && !sampleAgents.some(a=>a.slug===agent)?"":agent);
  const [tab,setTab]=useState(workspace);
  const overview=!["test","release","investigate","activity"].includes(tab??"");
  const [result,set]=useState<Report|null>();
  const [failed,fail]=useState(false);
  const [attempt,retry]=useState(0);
  useEffect(()=>{
    if(demo) return;
    const controller=new AbortController();
    fetch("/api/assurance?"+new URLSearchParams({agent:slug}),{signal:controller.signal,cache:"no-store"})
      .then(async r=>{
        if(!r.ok) throw Error();
        const value=await r.json();
        if(controller.signal.aborted) return;
        if(slug && value.agent!==slug) throw Error();
        set(value.agents.length?value:null);
        if (slug && value.agents.length) remember({slug,id:value.agent_id});
      }).catch(()=>{if(!controller.signal.aborted) fail(true)});
    return ()=>controller.abort();
  },[demo,slug,attempt,remember]);
  const data=demo?example(slug||sampleAgents[0].slug):result;
  function change(agent:string, next=tab) {
    if (next===undefined) return;
    setTab(next);
    const params=new URLSearchParams({agent,tab:next});
    if(demo) params.set("demo","1");
    window.history.replaceState(null,"","/reliability?"+params);
  }
  if(failed) return <p role="alert" className="card p-5">Couldn’t load reliability data. <button className="text-signal" onClick={()=>{change("");remember(null);select("");fail(false);retry(n=>n+1)}}>Reload agents</button></p>;
  if(data===null) return <div className="card p-5 text-sm">No registered agents. <Link className="text-signal" href="/setup">Connect an agent →</Link></div>;
  if(!data) return <p role="status" className="card p-5 text-sm">Loading reliability data…</p>;
  return <div className="space-y-4">
    <div className="flex flex-wrap items-end gap-3">
      <div className="w-full sm:w-96">
        <label htmlFor="reliability-agent" className="mb-1.5 block text-xs font-medium text-fg-muted">Agent</label>
        <AgentPicker id="reliability-agent" by="slug" value={data.agent}
          agents={data.agents.map(a=>({id:a.slug,slug:a.slug,display_name:a.slug}))}
          hint={a=>{const n=data.agents.find(x=>x.slug===a.slug)?.open??0; return n+(n===1?" open incident":" open incidents")}}
          onChange={next=>{change(next);set(undefined);select(next)}}
          className="h-12 w-full cursor-pointer text-ellipsis rounded-xl border border-line-bright bg-ink-800 pl-4 font-display text-lg font-semibold text-fg transition-colors placeholder:text-fg-muted hover:border-signal/60 focus:cursor-text focus:border-signal focus:outline-none focus:ring-1 focus:ring-signal/30"/>
      </div>
      {workspace===undefined ?
        <Link className="flex h-12 items-center sm:ml-auto text-sm font-medium text-signal hover:underline" href={"/reliability?"+new URLSearchParams({agent:data.agent,demo:String(Number(demo))})}>Agent reliability ↗</Link> :
        !overview && <span className={"rounded-full sm:mb-3 border border-current px-2 py-0.5 text-xs "+tone[data.status]}>{verdict[data.status]}</span>}
    </div>
    <Dashboard key={data.agent} data={data} demo={demo} workspace={tab} selectTab={next=>change(data.agent,next)}/>
  </div>;
}
