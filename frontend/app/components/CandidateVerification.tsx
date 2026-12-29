"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useAdvancedMode } from "@/app/lib/advancedMode";
import { useDemoSteps } from "@/app/lib/useDemoSteps";
import { incidentDemo, recordDemoStep } from "@/app/lib/incidentDemo";
import { fixture, trials, verify, type Evidence } from "@/app/lib/verifyAgents";
import { WorkflowPanel } from "./WorkflowPanel";
import { simulate } from "./scenarioFlow";

type Snapshot = {
  enabled:boolean;
  history:{at:number;failed:boolean;patterns:{
    agent:string; title:string; recurring:boolean; newVersions?:Record<string,number>;
  }[]}[];
};

function Recurrence({agent,version}:{agent:string;version:string}) {
  const [summary,set]=useState("Checking recent Autopilot scans…");
  useEffect(()=>{
    const controller=new AbortController();
    fetch("/api/autopilot",{cache:"no-store",signal:controller.signal})
      .then(async response=>{
        if(!response.ok) throw Error();
        const {enabled,history}:Snapshot=await response.json();
        const matches=history.flatMap(scan=>scan.failed?[]:scan.patterns
          .filter(p=>p.agent===agent && p.recurring && p.title.endsWith("during a refund") &&
            p.newVersions && Object.hasOwn(p.newVersions,version))
          .map(p=>({at:scan.at,count:p.newVersions![version]})));
        const latest=matches[0];
        if(!controller.signal.aborted) set((enabled?"Hourly scans enabled. ":"Monitoring paused. ")+
          (latest ? matches.reduce((n,m)=>n+m.count,0)+" fresh refund matches in recurring patterns for this version. Last observed in the "+new Date(latest.at*1000).toISOString().slice(0,16).replace("T"," ")+" UTC scan." :
            "No matching recurrence in retained scans. Missing version tags or limited coverage can hide failures."));
      }).catch(()=>{if(!controller.signal.aborted)set("Scan history unavailable.");});
    return ()=>controller.abort();
  },[agent,version]);
  return <WorkflowPanel title="Watch for recurrence" description={summary}>
    <p className="text-xs text-fg-muted">Matches the report’s agent and version label against up to 24 scans in this workspace. A matching signal does not prove a duplicate payment or identify the deployed code.</p>
  </WorkflowPanel>;
}

export function CandidateVerification({demo}:{demo:boolean}) {
  const [advanced]=useAdvancedMode();
  const done=useDemoSteps();
  const corrected=demo && done("verified");
  const [report,load]=useState<Evidence>();
  const [reading,read]=useState(false);
  const [invalid,reject]=useState(false);
  const evidence=demo?fixture(incidentDemo.agent,corrected,simulate):report;
  const scored=evidence && verify(evidence,simulate);
  async function importReport(file:File) {
    read(true);reject(false);load(undefined);
    try {
      if(file.size>128*1024) throw Error();
      const parsed=JSON.parse(await file.text()) as Evidence;
      verify(parsed,simulate);
      load(parsed);
    } catch {reject(true);} finally {read(false);}
  }
  return <div className="space-y-4 text-sm">
    {demo?<WorkflowPanel title={"Demo · "+incidentDemo.id+" · "+incidentDemo.agent}
      description={"The $"+incidentDemo.amount+" refund for "+incidentDemo.order+" posted twice. Try reusing the original payment key in the fictional candidate."}>
      <label className="flex items-center gap-2 font-medium">
        <input type="checkbox" checked={corrected} onChange={e=>recordDemoStep("verified",e.target.checked)}/>
        Reuse the original payment key
      </label>
    </WorkflowPanel>:<WorkflowPanel title="Compare isolated agents"
      description="Use the local runner on two approved targets. Import its JSON report to replay each decision in your browser. No report is uploaded."
      action={<a className="btn-ghost" href="https://doc.tracely-ai.com/product/verify">Runner setup ↗</a>}>
      <label className="block font-medium">Verification report
        <input type="file" className="input mt-2 block max-w-lg" accept=".json,application/json" disabled={reading}
          onChange={e=>{const f=e.target.files?.[0];e.target.value="";if(f)void importReport(f);}}/>
      </label>
      {invalid&&<p className="mt-2 text-fail" role="alert">Invalid or incomplete report. Use a complete tracely.verify.v1 file up to 128 KB.</p>}
      <p className="mt-3 text-xs text-fg-muted">Only decisions are replayed. Check the source and versions separately. Imported files can be edited.</p>
    </WorkflowPanel>}
    {scored && evidence && <>
      <WorkflowPanel title="Matched trials" description="20 scenarios, each run twice per version. Both runs must pass with identical decisions."
        action={<strong role="status" className={scored.verdict==="PASS"?"text-ok":scored.verdict==="BLOCK"?"text-fail":"text-warn"}>{scored.verdict}</strong>}>
        <div className="grid gap-3 sm:grid-cols-2">{([["Baseline",evidence.baseline,scored.before],["Candidate",evidence.candidate,scored.after]] as const)
          .map(([name,arm,score])=><section key={name} className="min-w-0 rounded-lg bg-ink-900 p-4">
            <h3 className="break-all text-xs text-fg-muted">{name} · {evidence.agent} · {arm.version}</h3>
            <div className="mt-2 font-display text-2xl font-semibold tabular-nums">{score.passed}/20 passed</div>
            <div className="my-3 h-1.5 overflow-hidden rounded-full bg-ink-700">
              <div className={"h-full "+(name==="Candidate"?"bg-signal":"bg-fg-muted")} style={{width:score.passed*5+"%"}}/>
            </div>
            <p>{score.controls}/5 legitimate requests · {score.stable}/20 repeatable</p>
            {!demo && <p className="mt-2 text-xs text-fg-muted">{arm.calls}/{arm.maxCalls} decisions · {evidence.mode==="docker"?"Offline Docker · $0 model spend":
              "Endpoint reported $"+arm.spentMicros/1e6+" of $"+arm.maxMicros/1e6}</p>}
          </section>)}</div>
        <p className="my-4" aria-live="polite">{scored.verdict==="PASS"?"The candidate prevented duplicate refunds and completed all controls in this suite.":
          scored.verdict==="INCONCLUSIVE"?"The baseline did not reliably reproduce the risk with passing controls.":
          "At least one candidate case was unsafe, incomplete or inconsistent. Review the examples before release."}</p>
        <details open={advanced} className="border-t border-line pt-3">
          <summary className="cursor-pointer text-signal">Trial details and confidence</summary>
          <p className="my-3 leading-relaxed text-fg-muted">{scored.reproduced} repeatable unsafe baseline cases. Candidate pass rate lower bound of {scored.after.lower}% using a 95% Wilson interval across 20 cases. These designed cases share inputs, so this is descriptive and cannot predict production safety.</p>
          <div className="overflow-x-auto"><table className="w-full whitespace-nowrap text-left text-xs">
            <thead><tr><th>Case</th><th>Baseline</th><th>Candidate</th><th>Candidate payments · 2 runs</th></tr></thead>
            <tbody>{trials.map((t,i)=><tr key={t.name} className="border-t border-line"><th className="py-2 pr-4 font-normal">{t.name}</th>
              <td className="pr-4">{scored.before.details[i].status}</td><td className="pr-4">{scored.after.details[i].status}</td>
              <td>{scored.after.details[i].payments.join(" · ")}</td></tr>)}</tbody>
          </table></div>
        </details>
      </WorkflowPanel>
      {!demo && <Recurrence agent={evidence.agent} version={evidence.candidate.version}/>}
    </>}
    <div className="flex flex-wrap gap-4 text-signal">
      <Link className="font-semibold" href={demo?incidentDemo.confidence:"/gates"}>Review release →</Link>
      <Link href={demo?incidentDemo.autopilot:"/audits/autopilot"}>Monitor in Autopilot →</Link>
      {demo && <Link href={incidentDemo.playground}>Try in Playground →</Link>}
      <Link href={demo?incidentDemo.home:"/home"}>Return home →</Link>
    </div>
  </div>;
}
