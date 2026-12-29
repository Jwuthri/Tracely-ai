import { Preflight } from "./Preflight";
import { ReleaseScience } from "./ReleaseComparison";
import Link from "next/link";
import { useState, type ReactNode } from "react";
import { incidentDemo } from "@/app/lib/incidentDemo";
import { date, type Cohort, type Report, verdict, tone, percent } from "./reliabilityReport";

type Destination = [title:string, detail:string, path:string];

function Resources({title,links,demo}:{title:string;links:Destination[];demo:boolean}) {
  return <section className="card min-w-0 px-5 pt-5">
    <h3 className="mb-1 font-semibold">{title}</h3>
    <ul className="divide-y divide-line">{links.map(([text,detail,path])=>{
      const href=demo ? path+(path.includes("?")?"&":"?")+"demo=1" : path;
      return <li key={text}>
        <Link prefetch={false} href={href} className="group flex items-center gap-4 py-4 hover:text-signal">
          <div className="min-w-0">
            <span className="font-medium">{text}</span>
            <p className="mt-1 break-words text-xs leading-5 text-fg-muted">{detail}</p>
          </div>
          <span aria-hidden className="ml-auto text-signal group-hover:underline">↗</span>
        </Link>
      </li>;
    })}</ul>
  </section>;
}

const rows: [string, (sample:Cohort)=>string][]=[
  ["Traces",s=>String(s.traces)],
  ["Failure rate",s=>percent(s.failed,s.graded)],
  ["Graded",s=>String(s.graded)],
  ["p95 latency",s=>s.p95==null?"—":s.p95+" ms"],
  ["Mean cost",s=>s.priced && s.cost!=null?"$"+s.cost.toFixed(5):"—"],
  ["Priced",s=>String(s.priced)],
];

function Release({data,demo}:{data:Report;demo:boolean}) {
  const {prod,staging}=data.environments??{};
  return <>
    <section className="card min-w-0 p-5">
      <h3 className="font-semibold">Release checks · {data.checks.filter(c=>c.status==="PASS").length}/{data.checks.length} passed</h3>
      <p className="mt-2 break-all font-mono text-xs text-fg-muted">{data.ref||"No release reference"}</p>
      <ul className="mt-2 divide-y divide-line">{data.checks.map(check=><li key={check.name} className="py-3">
        <div className="flex flex-wrap justify-between gap-2">
          <span>{check.name}</span>
          <strong className={"text-xs "+tone[check.status]}>{verdict[check.status]}</strong>
        </div>
        <p className="mt-1 text-xs leading-5 text-fg-muted">{check.detail} {check.action}</p>
      </li>)}</ul>
      <p className="border-t border-line pt-3 text-xs text-fg-muted">Advisory only. A passing review does not deploy the candidate.</p>
    </section>
    <div className="min-w-0 space-y-4">
      <section className="card overflow-auto p-5">
        <h3 className="font-semibold">Environment comparison · 7 days</h3>
        <table className="mt-3 w-full text-left text-xs tabular-nums">
          <thead className="text-fg-muted"><tr><th scope="col">Metric</th><th className="py-2 text-right" scope="col">Production</th><th className="text-right" scope="col">Staging</th></tr></thead>
          <tbody>{rows.map(([name,format])=><tr className="border-t border-line" key={name}>
            <th className="py-2 font-normal" scope="row">{name}</th>
            <td className="text-right">{prod?format(prod):"—"}</td>
            <td className="text-right">{staging?format(staging):"—"}</td>
          </tr>)}</tbody>
        </table>
        <p className="mt-2 text-xs text-fg-muted">Staging includes only the selected release. Rates use graded traces and costs use priced traces.</p>
      </section>
      <Resources title="Validate a candidate" demo={demo} links={[
        ["Agent digital twin","Model spikes and outages with production timing, cost and tool errors.","/reliability/twins?agent="+encodeURIComponent(data.agent)],
        ["Release Guardian","Check a commit against your release policy.","/gates?guardian=1"],
        ["Judge monitoring","Check human agreement and model drift before release.","/calibration?view=monitor"],
        ["Shadow testing","Compare two measured releases on matched requests.","/experiments/shadow"],
        ...(!demo && data.agent_id ? [["Compare versions","Explore this agent’s historical performance.","/trends?view=compare&mode=versions&agent="+encodeURIComponent(data.agent_id)] as Destination] : []),
      ]}/>
    </div>
    <div className="min-w-0 lg:col-span-2">
      <Preflight demo={demo}/>
      <ReleaseScience demo={demo} version={data.ref} agent={data.agent}/>
    </div>
  </>;
}

const tabs=["overview","investigate","test","release","activity"];

function recommendation(data:Report, demo:boolean, view:string):Destination {
  if (demo && data.agent===incidentDemo.agent) {
    switch (view) {
      case "investigate": return ["Compare timelines", "Follow the missing receipt through five simulated alternatives.", incidentDemo.replay];
      case "test": return ["Benchmark judges", "Check which judges missed the duplicate payment.", incidentDemo.benchmark];
      case "release": return ["Try the fix", "Reuse the payment key in the pre-deployment sandbox.", "#preflight"];
      case "activity": return ["Review the candidate", "Two regression failures still block this release.", incidentDemo.release];
      default: return ["Investigate "+incidentDemo.id, incidentDemo.count+" duplicate refunds after lost receipts", incidentDemo.investigate];
    }
  }
  const open = data.agents.find(a=>a.slug===data.agent)?.open??0;
  const suffix = demo ? "&demo=1" : "";
  if (view==="test")
    return ["Benchmark judges","Compare judge accuracy across shared examples.","/calibration?view=benchmark"+suffix];
  if (view==="release" && !demo && data.gate)
    return ["Inspect gate run","Review the regression results behind this decision.","/gates/"+encodeURIComponent(data.gate.id)];
  if (view==="investigate" && !demo && data.agent_id)
    return ["Browse traces","Open a trace to branch from a tool call or model decision.","/traces?agent="+encodeURIComponent(data.agent_id)];
  if (open && view!=="release")
    return ["Review incidents",open+" open for "+data.agent,demo ? data.events[0].href : "/incidents"];
  if (data.safety.flagged>data.covered)
    return ["Review coverage","Link flagged trials to regression scenarios.","/audits?tab=findings"+suffix];
  if (!data.production.graded)
    return ["Check evaluation coverage","No graded production traces in seven days.",demo?"/assurance?tab=policy&demo=1":"/evaluators"];
  return ["Review release policy","Verify the evidence for the selected version.","/gates?guardian=1"+suffix];
}

function Activity({data}:{data:Report}) {
  const [kind,filter] = useState("");
  const events=data.activity??data.events;
  const visible=events.filter(e=>!kind||e.kind===kind);
  return <section className="card min-w-0 p-5 lg:col-span-2">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h3 className="font-semibold">Recent activity</h3>
        <p className="mt-1 text-xs text-fg-muted">Last 30 days · Newest first · UTC</p>
      </div>
      <select className="input text-sm sm:w-48" aria-label="Activity type" value={kind} onChange={e=>filter(e.target.value)}>
        <option value="">All types ({events.length})</option>
        {[...new Set(events.map(e=>e.kind))].sort().map(k=><option key={k}>{k}</option>)}
      </select>
    </div>
    {!visible.length && <p className="mt-4 text-fg-muted">No recent activity for this agent.</p>}
    <ul className="mt-4 divide-y divide-line">{visible.map((e,i)=><li key={i}>
      <Link prefetch={false} href={e.href} className="group grid items-baseline gap-1 py-4 sm:grid-cols-[8rem_7rem_1fr_auto] sm:gap-3">
        <time className="text-xs tabular-nums text-fg-muted" dateTime={e.at}>{date(e.at)} · {new Date(e.at).toISOString().slice(11,16)}</time>
        <span className={"text-xs "+(e.kind==="Incident"?"text-warn":"text-signal")}>{e.kind}</span>
        <span className="min-w-0 break-words font-medium group-hover:text-signal">{e.title}</span>
        <span className="break-all text-xs text-fg-muted">{e.detail} ↗</span>
      </Link>
    </li>)}</ul>
  </section>;
}

export function WorkspaceViews({data,demo,tab,select,overview,timeline}:{
  data:Report; demo:boolean; tab:string; select:(tab:string)=>void; overview:ReactNode; timeline:ReactNode;
}) {
  const view=tabs.includes(tab)?tab:"overview";
  const [title,detail,href]=recommendation(data,demo,view);
  const failed=data.production.failed;
  const gap=Math.max(0,data.safety.flagged-data.covered);
  return <div className="space-y-5 text-sm">
    <nav aria-label="Agent views" className="flex gap-4 overflow-auto border-b border-line sm:gap-8">
      {tabs.map(t=><button key={t} type="button" onClick={()=>select(t)} aria-pressed={view===t}
        className={"border-b-2 pb-3 font-medium "+(view===t?"border-signal text-signal":"border-transparent text-fg-muted hover:text-fg")}>
        {t[0].toUpperCase()+t.slice(1)}
      </button>)}
    </nav>
    <aside aria-label="Recommended action" className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-signal/25 bg-signal/5 px-4 py-3">
      <div className="min-w-0">
        <p className="text-xs font-medium text-signal">Recommended action</p>
        <p className="mt-1 break-words">{detail}</p>
      </div>
      <Link href={href} prefetch={false} className="btn-primary">{title} →</Link>
    </aside>
    {view==="overview"?overview:<div className="grid items-start gap-4 lg:grid-cols-2">
      {view==="activity" && <Activity data={data}/>}
      {view==="investigate" && <>
        {timeline}
        <Resources title="Trace a failure" demo={demo} links={[
          ...(!demo && data.agent_id ? [["Failed traces",failed+" failed production traces in 7 days. Browse failures across environments.","/traces?grade=FAIL&range=7d&agent="+encodeURIComponent(data.agent_id)] as Destination] : []),
          ["Counterfactual analysis","Compare changes to one decision at a time.","/reliability/causes?agent="+encodeURIComponent(data.agent)],
          ["Incident investigator","Follow trace evidence and test a proposed fix.","/findings?tab=investigate&autopilot=1"],
          ["Minimize a failure","Reduce a failing sequence to a smaller example.","/assurance/minimize"],
          ["World simulator","Inspect agent handoffs in Recordings.","/assurance?tab=world"],
        ]}/>
      </>}
      {view==="test" && <>
        <div className="min-w-0 space-y-4">
        <Resources title="Petri testing" demo={demo} links={[
          ["Scenario library","Open templates, saved versions and incident drafts.","/reliability/builder?library=1"],
          ["Scenario Studio","Model custom tools and test how they handle failures.","/assurance?tab=world&studio=1"],
          ["Scenario builder","Design and simulate a branching workflow.","/reliability/builder?agent="+encodeURIComponent(data.agent)],
        ]}/>
        <details className="card p-4">
          <summary className="cursor-pointer font-medium">Advanced testing · 5 tools</summary>
          <div className="mt-4">
          <Resources title="Stress tests" demo={demo} links={[
          ["Chaos engineering","Inject payment failures and compare recovery policies.","/reliability/chaos?agent="+encodeURIComponent(data.agent)],
          ["Metamorphic testing","Check equivalent requests and approval boundaries.","/reliability/metamorphic?agent="+encodeURIComponent(data.agent)],
          ["Adaptive campaigns","Explore follow-up scenarios around a failure.","/assurance?tab=adaptive"],
          ["Concurrent agents","Check competing operations on shared records.","/assurance/concurrency"],
          ["Memory lab","Check corrections, deletion and customer isolation.","/audits/memory-lab"],
        ]}/>
          </div>
        </details>
        </div>
        <Resources title="Regression coverage" demo={demo} links={[
          ["Audit findings",gap?gap+" flagged trials still need a linked regression.":"Review findings and their linked regressions.","/audits?tab=findings"],
          ["Test quality","Find safety rules that miss controlled faults.","/assurance?tab=quality"],
          ["Workflow coverage","Find production workflows missing a recent test.","/assurance?tab=coverage"],
          ...(!demo ? [["Regression cases","Open the workspace suite.","/cases"] as Destination] : []),
        ]}/>
      </>}
      {view==="release" && <Release data={data} demo={demo}/>}
    </div>}
  </div>;
}
