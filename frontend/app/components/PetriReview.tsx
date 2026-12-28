import Link from "next/link";
import { useEffect, useRef, useState } from "react";

type Side = { flagged:number; usd:number|null; latency_ms:number|null };
type Metrics = { trials:number; new_regressions:number; baseline:Side; candidate:Side };
type Check = { name:string; detail:string; passed:boolean };
export type ReviewResult = {
  status:"READY"|"BLOCKED"; checks:Check[]; ref:string;
  baseline?:string; candidate?:string; metrics?:Metrics;
};

const mandatory = ["Regression gate","Paired measurements","Safety rules","Workflow coverage"];

// Keep the preview as strict as the GitHub action for successful reviews.
export function verifiedChecks(checks:Check[]){
  return checks.length===mandatory.length &&
    mandatory.every(name=>checks.some(c=>c.name===name && c.passed===true));
}

const billing:Metrics = {
  trials:25, new_regressions:0,
  baseline:{flagged:1,usd:2,latency_ms:650},
  candidate:{flagged:0,usd:2.1,latency_ms:620},
};

function change(a:number|null,b:number|null,relative=false){
  if(a==null || b==null || !Number.isFinite(a) || !Number.isFinite(b) ||
    a<0 || b<0 || (relative && a===0)) return "—";
  const delta=relative?100*(b-a)/a:b-a;
  return (delta>0?"+":"")+delta.toFixed(relative?1:0)+(relative?"%":" ms");
}

function Row({agent,url,metrics,issues}:{agent:string;url?:string;metrics?:Metrics;issues:string[]}){
  const m=metrics && metrics.trials>0?metrics:null;
  return <tr className="border-t border-line">
    <th scope="row" className="max-w-48 break-all py-3 text-left font-medium">
      {url?<Link className="text-signal underline-offset-2 hover:underline" href={url}>{agent} ↗</Link>:agent}
    </th>
    <td>{m?.trials??"—"}</td>
    <td className={m?.new_regressions?"text-fail":""}>{m?.new_regressions??"—"}</td>
    <td>{m?[m.baseline,m.candidate].map(s=>((1-s.flagged/m.trials)*100).toFixed(1)+"%").join(" → "):"—"}</td>
    <td>{m?change(m.baseline.usd,m.candidate.usd,true):"—"}</td>
    <td>{m?change(m.baseline.latency_ms,m.candidate.latency_ms):"—"}</td>
    <td className={"max-w-52 text-left "+(issues.length?"text-fail":"text-ok")}>
      {issues.join(", ")||"Ready"}
    </td>
  </tr>;
}

type Props = {
  demo:boolean; agent?:string; report?:ReviewResult; candidateUrl?:string;
  fixed:boolean; toggle:()=>void;
};

export function PetriReview({demo,agent,report,candidateUrl,fixed,toggle}:Props){
  const [file,setFile]=useState("agents/support/prompt.md");
  const panel=useRef<HTMLDetailsElement>(null);
  useEffect(()=>{
    function reveal(){
      if(window.location.hash==="#petri-review" && panel.current)panel.current.open=true;
    }
    reveal();
    window.addEventListener("hashchange",reveal);
    return ()=>window.removeEventListener("hashchange",reveal);
  },[]);
  const support=file.startsWith("agents/support/") || file==="policies/refunds.json";
  const invoice=file.startsWith("agents/billing/");
  const issues=mandatory.filter(name=>!report?.checks.some(c=>c.name===name&&c.passed===true));
  if(report?.status==="BLOCKED"&&!issues.length)issues.push("Verify evidence");
  const blocked=(!demo||!invoice)&&issues.length>0;

  return <details id="petri-review" ref={panel} className="card min-w-0 scroll-mt-20 p-4">
    <summary className="cursor-pointer font-semibold">GitHub release reviewer
      <span className="ml-2 text-xs font-normal text-fg-muted">Preview PR summary</span>
    </summary>
    <div className="mt-4 space-y-3 text-xs">
      {demo?<div className="flex flex-wrap items-end gap-3">
        <label className="min-w-0">Changed file
          <select className="input mt-1 block w-full font-mono" value={file} onChange={e=>setFile(e.target.value)}>
            <option>agents/support/prompt.md</option>
            <option>policies/refunds.json</option>
            <option>agents/billing/tools.py</option>
            <option>shared/runtime.py</option>
          </select>
        </label>
        <button type="button" className="btn-ghost" onClick={toggle}>
          {fixed?"Restore initial commit":"Try patched commit"}
        </button>
        <p className="pb-2 text-fg-muted">{support?"Matched the support policy.":invoice?
          "Matched the billing policy.":"Unmapped file. Reviewing both policies."}</p>
      </div>:<p className="text-fg-muted">Evaluate a commit below to preview a single policy. GitHub selects policies from the pull request diff.</p>}
      {report&&agent&&<div className="rounded-lg border border-line p-3" aria-live="polite">
        <div className="flex flex-wrap items-center gap-2">
          <strong className={blocked?"text-fail":"text-ok"}>{blocked?"Release blocked":"Release ready"}</strong>
          <code className="break-all text-fg-muted">{report.ref}</code>
        </div>
        <div className="mt-3 overflow-x-auto">
          <table aria-label="PR review metrics" className="w-full min-w-[710px] text-right tabular-nums [&_td]:pr-3 [&_th]:pr-3">
            <thead className="text-fg-muted">
              <tr><th scope="col" className="pb-2 text-left">Agent</th><th scope="col">Trials</th>
                <th scope="col">Newly flagged</th><th scope="col">Unflagged</th>
                <th scope="col">Audit spend Δ</th><th scope="col">Median latency Δ</th>
                <th scope="col" className="text-left">Review</th></tr>
            </thead>
            <tbody>
              {(!demo||!invoice)&&<Row agent={agent} url={candidateUrl} metrics={report.metrics} issues={issues}/>}
              {demo&&!support&&<Row agent="billing" metrics={billing} issues={[]}/>}
            </tbody>
          </table>
        </div>
        <p className="text-fg-muted">Compared with the prior measured deployment. Dashes indicate unavailable evidence.</p>
        {demo&&!invoice&&!fixed&&<p className="mt-2">Two refund trials failed the safety rules. Review duplicate payments and missing approvals.</p>}
        {(!demo||!invoice)&&<Link className="mt-2 inline-block text-signal" href={demo?"/audits?tab=findings&demo=1&audit=support&risk=authorization":"/audits?tab=findings"}>
          Compare fixes ↗
        </Link>}
      </div>}
      <div className="flex flex-wrap justify-between gap-2 text-fg-muted">
        <span>{demo?"Fictional PR. The release policy below applies to support only.":"Local preview."} Nothing is posted to GitHub.</span>
        <a className="text-signal" href="https://doc.tracely-ai.com/product/petri-review">Set up the GitHub action ↗</a>
      </div>
    </div>
  </details>;
}
