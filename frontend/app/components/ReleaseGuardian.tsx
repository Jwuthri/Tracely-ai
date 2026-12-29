"use client";

import { WatchLink } from "./WatchLink";
import Link from "next/link";
import { useEffect, useState } from "react";
import { PetriReview, verifiedChecks, type ReviewResult } from "./PetriReview";
import { DocLink } from "./DocLink";

type Audit = { id:string; agent:string; name:string };
const url="/api/guardian";
const demoAudit={id:"example",agent:"support",name:"Refund approvals"};
const field="input mt-1 w-full";
const thresholds=[
  ["min_coverage","Minimum coverage (%)",100],
  ["min_holdout_groups","Minimum holdout groups (0 disables)",500],
  ["min_study_score","Minimum Petri study score (0 disables)",100],
  ["min_shadow_pairs","Required shadow pairs (0 disables)",4],
  ["min_cases","Minimum cases",100000],
  ["max_age_hours","Maximum age (h)",168],
] as const;
const optional = (key:string)=>["min_shadow_pairs","min_study_score","min_holdout_groups"].includes(key);
type Policy=Record<typeof thresholds[number][0],number>;

function example(fixed:boolean, policy:Policy):ReviewResult {
  const tested=fixed?24:21;
  const checks=[
    {name:"Regression gate",detail:"148 promoted cases passed · 3h ago",passed:policy.min_cases<=148 && policy.max_age_hours>=3},
    {name:"Paired measurements",detail:"40 distinct prompts · "+(fixed?"No observed regressions":"2 newly flagged trials")+" · 2h ago"+(policy.min_study_score?(fixed?" · 96% study score":" · Missing studies"):"")+(policy.min_shadow_pairs?" · "+(fixed?"4 clear shadow pairs":"3 unsafe shadow decisions"):""),passed:fixed&&policy.min_study_score<=96&&policy.max_age_hours>=2},
    {name:"Safety rules",detail:fixed?"2 rules passed on all 40 trials":"2 trials blocked · Duplicate refund and missing approval",passed:fixed},
    {name:"Workflow coverage",detail:tested+" of 25 current workflows measured · "+tested*4+"%",passed:tested*4>=policy.min_coverage},
  ];
  if(policy.min_holdout_groups){
    checks[1].detail+=" · 8 holdout groups (minimum "+policy.min_holdout_groups+")";
    checks[1].passed=checks[1].passed && policy.min_holdout_groups<=8;
  }
  return {checks,status:checks.every(c=>c.passed)?"READY":"BLOCKED",ref:fixed?"98acaf1":"e2c417a",
    metrics:{
      trials:40,new_regressions:fixed?0:2,
      baseline:{flagged:0,usd:4,latency_ms:980},
      candidate:{flagged:fixed?0:2,usd:fixed?3.8:3.4,latency_ms:fixed?910:800},
    },
  };
}

export function ReleaseGuardian({demo}:{demo:boolean}) {
  const [audits,setAudits]=useState<Audit[]|null>(demo?[demoAudit]:null);
  const [selected,setSelected]=useState("");
  const [ref,setRef]=useState("");
  const [fixed,setFixed]=useState(false);
  const [limits,setLimits]=useState<Policy>({min_coverage:90,min_holdout_groups:0,min_study_score:0,min_shadow_pairs:0,min_cases:1,max_age_hours:24});
  const [rules,setRules]=useState(JSON.stringify([
    {kind:"prior",tool:"refund",field:"order_id",prior:"approve"},
    {kind:"unique",tool:"refund",field:"order_id"},
  ],null,2));
  const [result,setResult]=useState<ReviewResult>();
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const audit=audits?.find(a=>a.id===selected)??audits?.[0];
  const validPolicy=thresholds.every(([key,,max])=>Number.isInteger(limits[key]) && limits[key]>=((optional(key))?0:1) && limits[key]<=max);
  const report=demo?example(fixed,limits):result;
  useEffect(()=>{
    if(demo) return;
    const controller=new AbortController();
    fetch(url,{cache:"no-store",signal:controller.signal}).then(async r=>{
      const data=await r.json();
      if(!r.ok || !Array.isArray(data))throw Error();
      if(!controller.signal.aborted)setAudits(data);
    }).catch(()=>{if(!controller.signal.aborted)setError("Unable to load audits. Refresh to try again.");});
    return ()=>controller.abort();
  },[demo]);
  function clear() {setError("");setResult(undefined);}
  async function review() {
    if(!audit||demo||busy)return;
    clear();
    let parsed;
    try {
      parsed=JSON.parse(rules);
      if(!Array.isArray(parsed)||!parsed.length)throw Error();
    } catch {setError("Paste a JSON array containing at least one rule.");return;}
    setBusy(true);
    try {
      const r=await fetch(url,{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({...limits,audit_id:audit.id,agent:audit.agent,ref,rules:parsed})});
      const data=await r.json();
      if(!r.ok)throw Error(r.status===422?"Check your rules, thresholds and commit SHA.":"Unable to verify this commit.");
      if(data.ref!==ref || !Array.isArray(data.checks) || !["READY","BLOCKED"].includes(data.status) ||
        (data.status==="READY" && !verifiedChecks(data.checks)))throw Error("Incomplete or mismatched evidence.");
      setResult(data);
    } catch(e){setError(e instanceof Error?e.message:"Evidence unavailable.");}
    finally {setBusy(false);}
  }
  const href=(id:string)=>"/audits/"+encodeURIComponent(audit!.id)+"/runs/"+encodeURIComponent(id);
  return <div className="space-y-5 text-sm">
    <Link className="text-signal" href="/gates">← CI gates</Link>
    <div className="flex flex-wrap items-center gap-3">
      <h1 className="font-display text-2xl font-bold">Release Guardian</h1>
      <DocLink path="/product/guardian"/><WatchLink />
      <Link className="btn-ghost ml-auto" href={demo?"/gates?guardian=1":"/gates?demo=1"}>{demo?"View workspace":"Explore demo"}</Link>
    </div>
    <p className="text-fg-muted">{demo?"Fictional support releases. Thresholds update the decision locally. No workspace changes.":"Compare a versioned canary to the prior measured deployment. Run your CI gate and version-triggered audits first."}</p>
    <PetriReview demo={demo} agent={audit?.agent} report={validPolicy?report:undefined}
      candidateUrl={!demo&&audit&&report?.candidate?href(report.candidate):undefined}
      fixed={fixed} toggle={()=>setFixed(!fixed)}/>
    <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
      <form className="card min-w-0 p-5" onSubmit={e=>{e.preventDefault();void review();}}>
        <fieldset disabled={busy} className="min-w-0 space-y-4">
          <h2 className="font-semibold">Release policy</h2>
          {demo?<p>Refund approvals · support</p>:<>
            <label className="block">Agent and audit
              <select required className={field} value={audit?.id??""} onChange={e=>{clear();setSelected(e.target.value);}}>
                {audits?.map(a=><option key={a.id} value={a.id}>{a.agent} · {a.name}</option>)}
              </select>
            </label>
            {audits?.length===0 && <p>Import an agent into <Link href="/audits" className="text-signal">Audits</Link> to begin.</p>}
            <label className="block">Commit SHA
              <input className={field} required pattern="[0-9a-f]{40}" placeholder="40 lowercase hex digits" value={ref} onChange={e=>{clear();setRef(e.target.value);}}/>
            </label>
          </>}
          {thresholds.map(([key,label,max])=><label className="block" key={key}>{label}
            <input className={field} required type="number" title={((optional(key))?"0":"1")+" – "+max} min={(optional(key))?0:1} max={max} step="1" value={(optional(key))?limits[key]:limits[key]||""}
              onChange={e=>{clear();setLimits({...limits,[key]:Number(e.target.value)});}}/>
          </label>)}
          {!demo&&<Link className="block text-signal" href="/experiments/shadow">Run shadow checks ↗</Link>}
          <details>
            <summary className="cursor-pointer font-medium">Mandatory safety rules</summary>
            {!demo && <p className="my-2">Replace this example with your <Link className="text-signal" href="/audits?tab=rules">exported rules</Link>.</p>}
            <textarea aria-label="Rules JSON" readOnly={demo} value={rules} onChange={e=>{clear();setRules(e.target.value);}} rows={11} className="mt-2 w-full rounded-lg border border-line bg-ink-900 p-2 font-mono text-xs"/>
          </details>
          {demo?<button type="button" className="btn-ghost" onClick={()=>setFixed(!fixed)}>{fixed?"Show blocked release":"Show passing release"}</button>:
            <button className="btn-primary" disabled={!audit} type="submit">{busy?"Checking…":"Evaluate commit"}</button>}
        </fieldset>
      </form>
      <section aria-live="polite" className="card min-w-0 p-5">
        {!validPolicy?<p role="alert" className="text-fail">Check each threshold against the permitted range.</p>:error?<p role="alert" className="text-fail">{error}</p>:report?<>
          <div className="flex flex-wrap items-center gap-3">
            <strong className={"font-display text-xl "+(report.status==="READY"?"text-ok":"text-fail")}>{report.status}</strong>
            <code className="text-fg-muted">{report.ref.slice(0,8)}</code>
          </div>
          <div className="my-4 flex gap-1" aria-hidden>{report.checks.map(c=><span key={c.name} className={"h-1 flex-1 rounded-full "+(c.passed?"bg-ok":"bg-fail")}/>)}</div>
          {report.checks.map(c=><div className="border-t border-line py-3" key={c.name}>
            <p className="flex justify-between gap-2 font-medium">{c.name}<span className={c.passed?"text-ok":"text-fail"}>{c.passed?"Pass":"Blocked"}</span></p>
            <p className="mt-1 text-fg-muted">{c.detail}</p>
          </div>)}
          {report.baseline && report.candidate && <div className="flex gap-4 text-signal"><Link href={href(report.baseline)}>Previous measurement</Link><Link href={href(report.candidate)}>Candidate</Link></div>}
        </>:<p>{busy?"Reviewing the latest evidence…":"Choose your audit and enter a full commit SHA to evaluate this policy."}</p>}
        <p className="mt-4 text-xs leading-relaxed text-fg-muted">Every mandatory rule must pass on every candidate trial. Missing evidence blocks promotion. This check never deploys. Configure a required check in CI to enforce your policy.</p>
      </section>
    </div>
  </div>;
}
