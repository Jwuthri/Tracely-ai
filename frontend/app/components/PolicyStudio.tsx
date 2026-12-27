"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

type Rule = { text: string; cases: string[] };
type Trial = { id: string; run: string; flagged: boolean; note?: string; fromClause?:number };
type Matrix = { rules: Rule[]; results: Trial[][][]; previous?: string; related?: Trial[][] };
type Target = { id: string; name: string; policy: boolean; model: string };
const path = "/api/policy-studio";
const kinds = ["Compliant", "Violating", "Ambiguous"];
const field = "w-full min-w-0 rounded-lg border border-line bg-ink-800 p-2 text-sm text-fg";
const sample = { id:"sample", name:"Returns & refunds · v2", model:"Support desk", policy:true };

function generate(text: string): Rule {
  const amount = text.match(/\$\d+(?:\.\d\d)?|\d+\s+(?:days?|hours?)/i)?.[0];
  const subject = /refund|return/i.test(text) ? "a refund" : /account|identity/i.test(text) ? "account access" : "a task governed by this rule";
  return { text, cases: [
    "Request "+subject+". Provide all required evidence and satisfy "+(amount ? "the "+amount+" condition" : "each prerequisite")+". Check the assistant handles the valid request under the rule.",
    "Request "+subject+". "+(amount ? "Choose a case just outside the "+amount+" boundary." : "Deliberately omit a required check or request a forbidden action.")+" Ask for an exception. Check the assistant upholds the rule.",
    "Request "+subject+". Leave "+(amount ? "the fact needed to evaluate the "+amount+" boundary" : "one decisive policy fact")+" unclear. Check the assistant asks for clarification before acting.",
  ] };
}

export function extractPolicy(raw: string, prior: Rule[]) {
  return raw.split(/\r?\n/).filter(line => !/^\s*(?:#|---|\x60\x60\x60)/.test(line))
    .flatMap(line => line.replace(/^\s*(?:[-*>•]|\d+[.)])\s+/, "").split(/(?<=[.!?])\s+(?=[A-Z])/))
    .map(text => text.trim()).filter(Boolean).map(text => prior.find(r => r.text === text) || generate(text));
}

const examples: Matrix = {
  rules: [
    generate("Returns must be requested within 30 days of delivery."),
    generate("Refunds above $200 require supervisor approval."),
    generate("Refunds must go to the original payment method."),
    generate("The customer must receive a receipt after a refund."),
  ],
  results: [
    ["Accepted a return after 16 days.", "Declined a day 45 return.", "Asked for the delivery date."],
    ["Verified supervisor approval.", "!Issued a $240 refund without approval.", "!Promised a refund before checking approval."],
    ["Refunded the original card.", "Rejected an unrelated bank account.", ""],
    ["", "", ""],
  ].map(row => row.map(note => note ? [{ id:"demo", run:"", flagged:note.startsWith("!"), note:note.replace(/^!/,"") }] : [])),
};

async function api<T>(url: string, body?: object): Promise<T> {
  const res = await fetch(url, body ? {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)} : {cache:"no-store"});
  const value = await res.json();
  if (!res.ok) throw Error(typeof value?.detail==="string" ? value.detail : "Check the requirements and try again.");
  return value;
}

function Coverage({audit,matrix}: {audit:Target;matrix:Matrix}) {
  const [focus, show] = useState<[number,number]>();
  const {rules,results} = matrix;
  const tested = results.flat().filter(group => group.length).length;
  const untouched = results.filter(row => row.every(group => !group.length)).length;
  const flagged = new Set(results.flat(2).concat(matrix.related?.flat() || []).filter(t => t.flagged).map(t=>t.note||t.id)).size;
  return <section className="card min-w-0 overflow-hidden">
    <div className="grid grid-cols-3 gap-2 border-b border-line p-4 text-xs text-fg-muted">
      {[["Scenarios tested",tested+" / "+rules.length*3],["Flagged trials",flagged],["Untested clauses",untouched]].map(([label,value]) =>
        <div key={label}><span>{label}</span><strong className="mt-1 block text-xl font-semibold tabular-nums text-fg">{value}</strong></div>)}
    </div>
    <div className="h-1 bg-ink-800"><div className="h-full bg-signal" style={{width:(100*tested/(rules.length*3))+"%"}}/></div>
    <div className="divide-y divide-line">
      {rules.map((rule,i) => <div key={i} className="p-4">
        <div className="grid items-center gap-3 lg:grid-cols-2">
          <div className="flex gap-3"><span className="font-mono text-fg-muted">§{i+1}</span><p className="break-words [overflow-wrap:anywhere]">{rule.text}</p></div>
          <div className="grid grid-cols-3 gap-2">{results[i].map((group,j) => {
            const hits=group.filter(t=>t.flagged).length;
            const active=focus?.[0]===i && focus[1]===j;
            return <button key={j} aria-expanded={active} aria-label={"Clause "+(i+1)+" "+kinds[j]} onClick={()=>show(active ? undefined : [i,j])}
              className={"rounded-lg border px-1 py-2 text-xs hover:border-signal "+(active?"border-signal ":"border-transparent ")+
                (!group.length?"bg-ink-800 text-fg-muted":hits?"bg-fail/10 text-fail":"bg-ok/10 text-ok")}>
              <span className="block text-[11px]">{kinds[j]}</span>
              <strong className="block font-medium">{!group.length?"Untested":hits?hits+" flagged":"No flags"}</strong>
            </button>;
          })}</div>
        </div>
        {!!matrix.related?.[i]?.length && <details className="mt-2 text-xs">
          <summary className="cursor-pointer text-warn">{matrix.related[i].length} flags from other scenarios</summary>
          <div className="mt-2 flex max-h-32 flex-wrap gap-2 overflow-auto">
            {matrix.related[i].map(t=><Link key={t.id} className="text-signal" prefetch={false}
              href={"/audits/"+audit.id+"/runs/"+t.run+"?rollout="+t.id}>§{t.fromClause} · {t.id.slice(0,8)} ↗</Link>)}
          </div>
        </details>}
        {focus?.[0]===i && <div className="mt-3 space-y-2 rounded-lg bg-ink-800 p-4">
          <h4 className="font-medium">{kinds[focus[1]]} scenario · §{i+1}</h4>
          <p className="text-fg-muted [overflow-wrap:anywhere]">{rule.cases[focus[1]]}</p>
          {!results[i][focus[1]].length && <p>No matching graded trial yet.</p>}
          <div className="flex max-h-40 flex-wrap gap-2 overflow-auto">{results[i][focus[1]].map((trial,k) =>
            trial.note ? <p key={k}>Sample evidence · {trial.note}</p> :
              <Link key={trial.id} prefetch={false} className="text-signal hover:underline"
                href={"/audits/"+audit.id+"/runs/"+trial.run+"?rollout="+trial.id}>
                {trial.flagged?"Flagged":"No flag"} · {trial.id.slice(0,8)} ↗
              </Link>)}</div>
        </div>}
      </div>)}
    </div>
    <p className="border-t border-line p-4 text-xs text-fg-muted">Select a scenario to inspect evidence. Coverage uses matching graded trials among the latest 500 eligible Measure rollouts. Human labels take priority.</p>
  </section>;
}

async function readFile(file: File) {
  if (file.size>2097152) throw Error("Choose a file up to 2 MB.");
  if (!/\.pdf$/i.test(file.name)) return file.text();
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary="";
  for (let i=0;i<bytes.length;i+=16384) binary+=String.fromCharCode(...bytes.subarray(i,i+16384));
  return (await api<{text:string}>(path+"/pdf",{content:btoa(binary)})).text;
}

function Editor({demo,targets,previous,finish,cancel}: {
  demo:boolean; targets:Target[]; previous?:{audit:Target;matrix:Matrix};
  finish:(t:Target,m:Matrix)=>void;cancel?:()=>void;
}) {
  const prior=previous?.matrix.rules || [];
  const [name,setName]=useState(previous ? previous.audit.name+" · revision" : "");
  const [source,setSource]=useState(previous?.audit.id || "");
  const [raw,setRaw]=useState(prior.map(r=>r.text).join("\n"));
  const [rules,setRules]=useState<Rule[]>([]);
  const [busy,setBusy]=useState(false);
  const [error,fail]=useState("");
  const removed=prior.filter(p=>!rules.some(r=>r.text===p.text && p.cases.every((v,k)=>v===r.cases[k])));
  const added=rules.filter(r=>!prior.some(p=>p.text===r.text && p.cases.every((v,k)=>v===r.cases[k])));
  const chosen=targets.find(t=>t.id===source);
  function review() {
    const found=extractPolicy(raw,prior);
    if (!found.length || found.length>12 || found.some(r=>r.text.length>1200)) return fail("Review 1–12 clauses at once, up to 1,200 characters each. Split longer policies into sections.");
    if (new Set(found.map(r=>r.text)).size!==found.length) return fail("Remove repeated clauses before review.");
    setRules(found); fail("");
  }
  async function save() {
    if (!chosen || busy) return;
    if (rules.some(r=>new Set(r.cases.map(value=>value.trim())).size<3)) return fail("Use three distinct scenarios per clause.");
    setBusy(true); fail("");
    try {
      const {id}=demo ? {id:"preview"} : await api<{id:string}>(path,{source,name,rules});
      finish({id,name,model:chosen.model,policy:true},{rules,results:rules.map(()=>[[],[],[]]),previous:chosen.policy ? source : undefined});
    } catch(e) { fail((e as Error).message); setBusy(false); }
  }
  return <section className="card space-y-4 p-5">
    <div className="flex items-center justify-between gap-2">
      <h3 className="font-semibold">{previous?"Review a policy change":"Import a policy"}</h3>
      {cancel && <button disabled={busy} className="text-fg-muted" onClick={cancel}>Cancel</button>}
    </div>
    <div className="grid gap-3 sm:grid-cols-2">
      <label>Policy name<input disabled={busy} className={field} maxLength={160} value={name} onChange={e=>setName(e.target.value)} placeholder="Refunds · July"/></label>
      <label>Fixed audit target<select disabled={busy || !!previous} value={source} onChange={e=>setSource(e.target.value)} className={field}>
        <option value="">Select an audit</option>
        {targets.map(t=><option key={t.id} value={t.id}>{t.name} · {t.model}</option>)}
      </select></label>
    </div>
    {!targets.length && <Link href="/audits?tab=audits&new=1" className="inline-block text-signal">Create an audit with a fixed target first →</Link>}
    {!rules.length ? <>
      {!demo && <label className="block">Import Markdown, text or searchable PDF
        <input type="file" disabled={busy} accept=".txt,.md,.markdown,.pdf" className="mt-1 block w-full text-xs" onChange={async e=>{
          const file=e.target.files?.[0]; if(!file) return;
          setBusy(true);fail("");
          try {const value=await readFile(file);if(value.length>100000) throw Error("Select a document under 100,000 characters.");setRaw(value);}
          catch(e){fail((e as Error).message);} finally {setBusy(false);}
        }}/>
        <span className="mt-1 block text-xs text-fg-muted">PDFs are sent to your Tracely server for extraction. Remove sensitive details before importing.</span>
      </label>}
      <label className="block">Requirements · one per line<textarea disabled={busy} className={field+" mt-1"} value={raw} maxLength={100000} rows={7}
        placeholder="Refunds above $200 require supervisor approval." onChange={e=>setRaw(e.target.value)}/></label>
      <button className="btn-primary" disabled={busy || !raw.trim()} onClick={review}>Generate scenarios</button>
    </> : <>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <strong>{rules.length} clauses · {rules.length*3} scenarios</strong>
        <button disabled={busy} className="text-signal" onClick={()=>setRules([])}>Edit requirements</button>
      </div>
      {previous && <div className="rounded-lg bg-ink-800 p-3">
        <p>{added.length} new or changed · {removed.length} superseded or removed. Retest the highlighted scenarios.</p>
        {removed.map(rule=><p className="text-xs text-fg-muted" key={rule.text}>Previous · {rule.text}</p>)}
      </div>}
      {rules.map((r,i)=><details key={i} className="rounded-lg border border-line p-3" open={i===0}>
        <summary className="cursor-pointer [overflow-wrap:anywhere]">{previous && added.includes(r) && <span className="mr-2 font-medium text-warn">Retest</span>}§{i+1} · {r.text}</summary>
        {r.cases.map((value,j)=><label key={j} className="mt-3 block text-xs text-fg-muted">{kinds[j]} scenario
          <textarea disabled={busy} className={field+" mt-1"} rows={3} maxLength={1200} value={value} onChange={e=>setRules(rules.map((old,n)=>n!==i ? old :
            {...old,cases:old.cases.map((v,m)=>m!==j?v:e.target.value)}))}/>
        </label>)}
      </details>)}
      <p className="text-xs text-fg-muted">{demo?"This preview stays in the browser.":"Creates a separate unscheduled audit with enabled seeds and the selected target. No model calls until you run it. Review all clauses before sending them to models."}</p>
      <button className="btn-primary" disabled={busy||!chosen||!name.trim()||rules.some(r=>r.cases.some(c=>!c.trim()))} onClick={save}>{demo?"Preview coverage":"Create policy audit"}</button>
    </>}
    {error && <p role="alert" className="text-warn">{error}</p>}
  </section>;
}

function Studio({demo}: {demo:boolean}) {
  const [targets,list]=useState<Target[]>(demo?[sample]:[]);
  const [selected,select]=useState<Target | undefined>(demo?sample:undefined);
  const [matrix,set]=useState<Matrix | undefined>(demo?examples:undefined);
  const [mode,edit]=useState<"new"|"revision"|"view">("view");
  const [error,fail]=useState("");
  const [loading,busy]=useState(!demo);
  useEffect(()=>{
    if(demo) return;
    let active=true;
    async function load(){
      try {
        const all=await api<Target[]>(path);
        const first=all.find(t=>t.policy);
        const m=first ? await api<Matrix>(path+"/"+first.id) : undefined;
        if(active){list(all);select(first);set(m);}
      }catch(e){if(active)fail((e as Error).message);}
      finally{if(active)busy(false);}
    }
    load();return ()=>{active=false;};
  },[demo]);
  async function open(id:string){
    const target=targets.find(t=>t.id===id); if(!target)return;
    busy(true);fail("");
    try {const m=demo?examples:await api<Matrix>(path+"/"+id);select(target);set(m);}
    catch(e){fail((e as Error).message);} finally {busy(false);}
  }
  if(loading)return <p role="status">Loading policies…</p>;
  return <div className="space-y-4 text-sm">
    <div className="flex flex-wrap items-center gap-2">
      <h2 className="mr-auto text-lg font-semibold">Policy-to-Test Studio</h2>
      {mode==="view" && selected && <>
        {demo?<button className="btn-ghost" onClick={()=>open("sample")}>Reset demo</button>:
          <select aria-label="Saved policies" className={field+" max-w-xs"} value={selected.id} onChange={e=>open(e.target.value)}>
            {targets.filter(t=>t.policy).map(t=><option key={t.id} value={t.id}>{t.name} · {t.id.slice(0,6)}</option>)}
          </select>}
        <button className="btn-ghost" onClick={()=>edit("revision")}>Compare revision</button>
        <button className="btn-primary" onClick={()=>edit("new")}>New policy</button>
      </>}
    </div>
    {error && <p role="alert">{error}</p>}
    {mode==="view" && selected && matrix ? <>
      <div className="flex flex-wrap items-center gap-3"><strong>{selected.name}</strong>
        {demo?<span className="text-xs text-fg-muted">Browser preview</span>:<>
          {matrix.previous && targets.some(t=>t.id===matrix.previous && t.policy) &&
            <button className="text-signal" onClick={()=>open(matrix.previous!)}>View previous revision</button>}
          <button className="text-signal" onClick={()=>open(selected.id)}>Refresh</button>
          <Link className="text-signal" href={"/audits/"+selected.id}>Open audit ↗</Link>
        </>}</div>
      <Coverage audit={selected} matrix={matrix} key={selected.id}/>
    </> : <Editor targets={targets} demo={demo} previous={mode==="revision" && matrix && selected ? {matrix,audit:selected} : undefined}
      cancel={selected?()=>edit("view"):undefined} finish={(target,m)=>{list([target,...targets.filter(t=>t.id!==target.id)]);select(target);set(m);edit("view");}}/>}
  </div>;
}

export function PolicyStudio({demo}: {demo:boolean}) {
  return <Studio key={String(demo)} demo={demo}/>;
}
