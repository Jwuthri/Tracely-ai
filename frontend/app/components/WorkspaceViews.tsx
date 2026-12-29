import { Preflight } from "./Preflight";
import { ReleaseScience } from "./ReleaseComparison";
import Link from "next/link";
import type { ReactNode } from "react";
import { type Cohort, type Report, verdict, tone, percent } from "./reliabilityReport";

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

const tabs=["overview","investigate","test","release"];
export function WorkspaceViews({data,demo,tab,select,overview,timeline}:{
  data:Report; demo:boolean; tab:string; select:(tab:string)=>void; overview:ReactNode; timeline:ReactNode;
}) {
  const view=tabs.includes(tab)?tab:"overview";
  const failed=data.production.failed;
  const gap=Math.max(0,data.safety.flagged-data.covered);
  return <div className="space-y-5 text-sm">
    <nav aria-label="Agent views" className="flex gap-4 overflow-auto border-b border-line sm:gap-8">
      {tabs.map(t=><button key={t} type="button" onClick={()=>select(t)} aria-pressed={view===t}
        className={"border-b-2 pb-3 font-medium "+(view===t?"border-signal text-signal":"border-transparent text-fg-muted hover:text-fg")}>
        {t[0].toUpperCase()+t.slice(1)}
      </button>)}
    </nav>
    {view==="overview"?overview:<div className="grid items-start gap-4 lg:grid-cols-2">
      {view==="investigate" && <>
        {timeline}
        <Resources title="Trace a failure" demo={demo} links={[
          ...(!demo && data.agent_id ? [["Failed traces",failed+" failed production traces in 7 days. Browse failures across environments.","/traces?grade=FAIL&range=7d&agent="+encodeURIComponent(data.agent_id)] as Destination] : []),
          ["Counterfactual analysis","Compare changes to one decision at a time.","/reliability/causes?agent="+encodeURIComponent(data.agent)],
          ["Incident investigator","Follow trace evidence and test a proposed fix.","/findings?tab=investigate"],
          ["Minimize a failure","Reduce a failing sequence to a smaller example.","/assurance/minimize"],
          ["World simulator","Inspect agent handoffs in Recordings.","/assurance?tab=world"],
        ]}/>
      </>}
      {view==="test" && <>
        <Resources title="Petri testing" demo={demo} links={[
          ["Scenario library","Open templates, saved versions and incident drafts.","/reliability/builder?library=1"],
          ["Scenario Studio","Model custom tools and test how they handle failures.","/assurance?tab=world&studio=1"],
          ["Scenario builder","Design and simulate a branching workflow.","/reliability/builder?agent="+encodeURIComponent(data.agent)],
          ["Chaos engineering","Inject payment failures and compare recovery policies.","/reliability/chaos?agent="+encodeURIComponent(data.agent)],
          ["Metamorphic testing","Check equivalent requests and approval boundaries.","/reliability/metamorphic?agent="+encodeURIComponent(data.agent)],
          ["Adaptive campaigns","Explore follow-up scenarios around a failure.","/assurance?tab=adaptive"],
          ["Concurrent agents","Check competing operations on shared records.","/assurance/concurrency"],
          ["Memory lab","Check corrections, deletion and customer isolation.","/audits/memory-lab"],
        ]}/>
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
