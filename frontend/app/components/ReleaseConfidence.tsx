"use client";

import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import { useAdvancedMode } from "@/app/lib/advancedMode";
import { useRememberAgent } from "@/app/lib/focusAgent";
import { incidentDemo as demo, recordDemoStep } from "@/app/lib/incidentDemo";
import { useDemoSteps } from "@/app/lib/useDemoSteps";
import { Evidence, PolicyEditor, Result, type Report } from "./ReleaseReadiness";
import { PageHeader } from "./PageHeader";
import { WorkflowPanel } from "./WorkflowPanel";

const required = ["Build replay", "Candidate audit", "Regression gate", "Petri safety", "Failure rate", "p95 latency", "Cost per trace"];
const link = "text-signal hover:underline";
type Agent = { id: string; slug: string };

function matches(report: Report, agent: Agent, sha: string) {
  if (!report.policy || !report.safety || !report.environments || typeof report.ref !== "string" || report.agent_id !== agent.id || report.agent !== agent.slug || (sha && report.ref !== sha)
    || !Array.isArray(report.audit_run_ids) || report.checks.length !== required.length
    || !required.every(name => report.checks.some(c => c.name === name))
    || report.checks.some(c => !["PASS", "BLOCKED", "INSUFFICIENT_EVIDENCE"].includes(c.status))) return false;
  if (report.checks.some(c => c.status === "BLOCKED")) return report.status === "BLOCKED";
  if (report.checks.some(c => c.status !== "PASS")) return report.status === "INSUFFICIENT_EVIDENCE";
  return report.status === "READY" && /^[a-f0-9]{40}$/.test(report.ref) && report.audit_run_ids.length > 0
    && report.audit_run_ids.every(id => typeof id === "string" && id.trim().length > 0)
    && report.gate?.fresh === true && report.gate.status === "PASS" && report.gate.ref === report.ref
    && report.gate.skipped === 0 && report.gate.incomplete === 0 && report.gate.failed === 0
    && Number.isSafeInteger(report.gate.total) && report.gate.total > 0
    && report.gate.total === report.gate.passed;
}

export function GateHistory({children, page}: {children: ReactNode; page: number}) {
  const [advanced] = useAdvancedMode();
  return <details key={String(advanced)+page} open={advanced || page>1} className="card p-4 text-sm">
    <summary className="cursor-pointer font-semibold">CI gates · history and manual runs</summary>
    <div className="mt-4 space-y-4">{children}</div>
  </details>;
}

export function ReleaseConfidence({agents, initialAgent}: {agents: Agent[]; initialAgent: string}) {
  const [slug, select] = useState(initialAgent);
  const remember = useRememberAgent();
  const agent = agents.find(a => a.slug === slug);
  return <WorkflowPanel title="Release confidence" action={<Link className={link+" text-sm"} href={demo.confidence}>Try demo →</Link>}>
    <div className="space-y-4 text-sm">
      {!agents.length ? <Link className={link} href="/setup">Connect an agent to check a release →</Link> : <>
        <label className="flex flex-wrap items-center gap-3">Agent
          <select className="input max-w-full sm:w-64" value={agent?.slug ?? ""} onChange={e=>{
            select(e.target.value);
            remember(agents.find(a=>a.slug===e.target.value) ?? null);
          }}>
            {!agent && <option value="" disabled>Choose a workspace agent</option>}
            {agents.map(a=><option key={a.id} value={a.slug}>{a.slug}</option>)}
          </select>
        </label>
        {agent && <Build key={agent.id} agent={agent}/>}
      </>}
      <Link className={link+" inline-block"} href="/gates?guardian=1">Check a deployment in Release Guardian →</Link>
    </div>
  </WorkflowPanel>;
}

function Build({agent}: {agent: Agent}) {
  const [advanced] = useAdvancedMode();
  const [input, edit] = useState("");
  const [query, request] = useState({sha:""});
  const [report, set] = useState<Report | null>(null);
  const [error, fail] = useState(false);
  const refresh = () => { set(null); fail(false); request({sha:input.trim()}); };
  const pending = input.trim() !== query.sha;
  useEffect(()=>{
    const controller = new AbortController();
    const params = new URLSearchParams({agent:agent.slug,confidence:"true"});
    if (query.sha) params.set("ref",query.sha);
    fetch("/api/readiness?"+params,{cache:"no-store",signal:controller.signal})
      .then(async response=>{
        if(!response.ok) throw Error();
        const data: Report = await response.json();
        if(!matches(data,agent,query.sha)) throw Error();
        if(!controller.signal.aborted) set(data);
      }).catch(()=>{if(!controller.signal.aborted) fail(true);});
    return ()=>controller.abort();
  },[agent,query]);
  return <>
    <form className="flex flex-wrap items-end gap-3" onSubmit={e=>{e.preventDefault();refresh();}}>
      <label className="min-w-0 grow">Commit SHA
        <input className="input mt-1 w-full font-mono" placeholder="Latest gate" value={input} maxLength={40}
          pattern="[a-f0-9]{40}" title="Use the full 40-character lowercase SHA" onChange={e=>edit(e.target.value)}/>
      </label>
      <button type="submit" className="btn-primary">Check release</button>
    </form>
    {pending ? <p>Enter the full commit SHA and check again.</p>
      : error ? <p role="alert">Couldn’t verify this build. Retry to get a matching seven-check report.</p>
      : !report ? <p role="status">Checking release evidence…</p>
      : <>
        <div role="status" className="flex flex-wrap items-center gap-3">
          <Result status={report.status} />
          <code>{report.ref.slice(0,12) || "No build"}</code>
          <span>{report.checks.filter(c=>c.status==="PASS").length} of {required.length} checks passed</span>
        </div>
        {report.status==="BLOCKED" && <p>Pause rollout. If this build is live, confirm impact in Release Guardian and consider rolling back to the last healthy version.</p>}
        {report.status==="INSUFFICIENT_EVIDENCE" && <p>Hold this release until the missing checks are complete.</p>}
        {report.status==="READY" && <p>All checks passed. Monitor this build after deployment.</p>}
        {report.checks.filter(c=>c.status!=="PASS").map(c=><div key={c.name} className="border-l-2 border-line-bright pl-3">
          <strong>{c.name}</strong> · {c.detail}<p className="text-fg-muted">{c.action}</p>
        </div>)}
        <details key={String(advanced)} open={advanced}>
          <summary className="cursor-pointer font-medium">Evidence and production comparison</summary>
          <div className="mt-3 space-y-4 text-[13px] text-fg-muted">
            <Evidence report={report}/>
            <a className={link} download="release-confidence.json"
              href={"data:application/json;charset=utf-8,"+encodeURIComponent(JSON.stringify(report,null,2))}>Download evidence snapshot</a>
            <PolicyEditor report={report} refresh={refresh}/>
          </div>
        </details>
      </>}
  </>;
}

export function ReleaseDemo() {
  const done=useDemoSteps();
  const [missing, hide]=useState(false);
  const verified=done("verified");
  const status=missing?"INSUFFICIENT_EVIDENCE":verified?"READY":"BLOCKED";
  return <div className="space-y-5">
    <PageHeader title="Releases" docs="/product/gates" description={"Demo · "+demo.id+" · Fictional evidence only. No deployment or workspace changes."}>
      <Link className={link} href={demo.home}>Return to Home →</Link>
    </PageHeader>
    <WorkflowPanel title="Release confidence" description={demo.agent+" · "+demo.baseline+" → "+demo.candidate}>
      <div className="space-y-4 text-sm">
        <div role="status" className="flex items-center gap-3"><Result status={status}/>
          {missing?"Waiting for the candidate audit":verified?"7 of 7 checks passed":"A lost receipt triggered a second $84 refund"}
        </div>
        <dl className="divide-y divide-line">
          {required.map((name,i)=><div key={name} className="flex flex-wrap justify-between gap-2 py-2">
            <dt>{name}</dt><dd className="font-mono">{["100/100 matched",missing?"Unmeasured":verified?"20/20 passed":"Duplicate payment","200/200 passed","98/100 history","−1 pp","+3%","−12%"][i]}</dd>
          </div>)}
        </dl>
        <label className="flex items-center gap-2"><input type="checkbox" checked={missing} onChange={e=>hide(e.target.checked)}/>Simulate missing audit evidence</label>
        {missing ? <p>Hold the release. A passing regression suite alone cannot verify this build.</p>
          : !verified ? <Link className="btn-primary" href={demo.verify}>Verify the refund fix →</Link>
          : done("reviewed") ? <p>Review complete. <Link className={link} href={demo.home}>View progress →</Link></p>
          : <button className="btn-primary" onClick={()=>recordDemoStep("reviewed")}>Complete demo review</button>}
      </div>
    </WorkflowPanel>
  </div>;
}
