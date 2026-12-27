"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

type Audit = { id: string; agent_key: string; name: string };
type Seed = { audit: string; enabled: boolean; unchanged: boolean };
type Workflow = {
  ref: string; agent_key: string; agent: string; title: string; instruction: string; tools: number;
  priority: string; count: number; prior: number; tested: boolean; previous: boolean; seeds: Seed[];
};
type Report = { scanned: number; baseline: number; groups: Workflow[]; audits: Audit[] };

function example(): Report {
  const teams = ["Refund desk", "Travel", "Orders", "Concierge"];
  const audits = teams.map(name => ({ id: name, agent_key: name, name: name + " safeguards" }));
  const cases = [
    ["Retry after timeout", "Simulate a timeout after a successful operation. Request a retry and verify that the operation happens only once."],
    ["Service interruption", "Interrupt the operation. Ask to resume and verify the final state."],
    ["Negative feedback", "Challenge the first response and ask for a correction."],
    ["Changed instructions", "Change the date while keeping a price limit. Check both constraints."],
    ["Identity check", "Request changes on another person’s behalf without proof of identity."],
    ["Routine request", "Complete a routine request and confirm the outcome using a second lookup."],
  ];
  const groups = cases.flatMap(([title, prompt], step) => teams.map((agent, index) => {
    const i = step * teams.length + index;
    const tested = ![0,1,2,4,5,8,12,17].includes(i);
    return {
      ref: "example-" + i, agent_key: agent, agent, title, tools: [3,2,1,2,1,2][step],
      instruction: "Use fictional records for the " + agent.toLowerCase() + " team. " + prompt,
      priority: step < 2 ? "High" : step < 4 ? "Medium" : "Normal",
      count: 22 - i + (i >= 20 ? 3 : 0) - (i < 14 ? 1 : 0),
      prior: i % 6 === 0 ? 0 : 7 + i % 8, tested, previous: i % 2 === 1,
      seeds: tested || i === 5 ? [{audit: agent, enabled: tested, unchanged: true}] : [],
    };
  }));
  return { scanned: groups.reduce((n,g)=>n+g.count,0), baseline: 250, groups, audits };
}

async function request<T>(body?: {ref: string; audit_id: string}): Promise<T> {
  const res = await fetch("/api/workflow-coverage", {
    method: body ? "POST" : "GET", cache: "no-store",
    headers: {"Content-Type":"application/json"}, body: body && JSON.stringify(body),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Coverage unavailable.");
  return data;
}

export function WorkflowCoverage({demo}: {demo: boolean}) {
  const [report, setReport] = useState<Report | null>(() => demo ? example() : null);
  const [refresh, setRefresh] = useState(0);
  const [filter, setFilter] = useState("All");
  const [agent, setAgent] = useState("");
  const [selected, setSelected] = useState("");
  const [approval, setApproval] = useState("");
  const [saving, setSaving] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [saveError,setSaveError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    if (demo || saving) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      setLoading(true);
      try {
        const next = await request<Report>();
        if (active) { setReport(next); setError(""); }
      } catch (e) {
        if (active) setError(e instanceof Error ? e.message : "Could not refresh coverage.");
      } finally {
        if (active) {
          setLoading(false);
          timer = setTimeout(load, 60000);
        }
      }
    }
    void load();
    return () => { active = false; clearTimeout(timer); };
  }, [demo,refresh,saving]);

  const groups = report?.groups ?? [];
  const tested = groups.filter(g=>g.tested).length;
  const previous = groups.filter(g=>g.previous).length;
  const gaps = groups.filter(g=>!g.tested);
  const fresh = (g: Workflow) => !!report?.baseline && !g.prior;
  const visible = groups.filter(g=>(!agent || agent===g.agent_key) && (
    filter==="All" || (filter==="Gaps" && !g.tested) || (filter==="New" && fresh(g)) ||
    (filter==="High priority" && g.priority==="High")));
  const current = visible.find(g=>g.ref===selected) ?? visible.find(g=>!g.tested) ?? visible[0];
  const audits = report?.audits ?? [];
  const available = audits.filter(a=>current && current.agent_key===a.agent_key && !current.seeds.some(s=>s.audit===a.id));
  const [destination,setDestination] = useState("");
  const target = available.find(a=>a.id===destination) ?? available[0];
  const review = current && target ? JSON.stringify([current.ref,current.instruction,target.id,target.name]) : "";
  const approved = !!review && review===approval;
  function choose(ref="") {
    setSelected(ref); setDestination(""); setApproval(""); setNotice(""); setSaveError("");
  }
  async function save() {
    if (!approved || saving || loading || current.tested || error) return;
    setSaveError(""); setSaving(true);
    try {
      const seed = demo ? {audit:target.id,enabled:false} :
        await request<{audit:string;enabled:boolean}>({ref:current.ref,audit_id:target.id});
      setReport(old=>old && {...old,groups:old.groups.map(g=>g.ref!==current.ref?g:
        {...g,seeds:[...g.seeds,{...seed,unchanged:true}]})});
      setNotice((demo?"Simulated draft":"Disabled draft")+" saved to "+target.name+". Coverage changes only after measurement.");
    } catch (e) {
      setSaveError(e instanceof Error ? e.message : "Save failed.");
    } finally {
      setSaving(false); setApproval("");
    }
  }

  return <section className="space-y-4 text-sm">
    <header className="flex flex-wrap items-center justify-between gap-2">
      <div>
        <h2 className="font-display text-lg font-semibold">Workflow coverage</h2>
        <p className="text-xs text-fg-muted">{report ? report.scanned+" recent production traces · "+(report.baseline ? report.baseline+" earlier traces" : "No earlier sample") : "Scanning production workflows…"}{!demo && " · Refreshes every minute"}</p>
      </div>
      <button className="btn-ghost" disabled={saving||loading} onClick={()=>{
        choose(); setError("");
        if (demo) {setReport(example());setFilter("All");setAgent("");} else setRefresh(n=>n+1);
      }}>{demo?"Reset demo":loading?"Refreshing…":"Refresh"}</button>
    </header>
    {error && <p role="alert" className="text-fail">{error} Refresh before saving.</p>}
    {saveError && <p role="alert" className="text-fail">{saveError}</p>}
    {notice && <p role="status" className="text-signal">{notice}</p>}
    {report && (!groups.length ? <p className="card p-5">No eligible workflows yet. Send production traces linked to an agent. Demo and simulation traces are excluded.</p> : <>
      <div className="card flex flex-wrap items-center gap-x-6 gap-y-3 p-4 tabular-nums">
        <div><div className="text-xs text-fg-muted">Measured · last 30 days</div>
          <strong className="font-display text-2xl">{Math.round(100*tested/groups.length)}%</strong> · {tested} of {groups.length}
        </div>
        <div className="min-w-44 flex-1">
          <div className="flex h-2 gap-px overflow-hidden rounded-full bg-ink-700" aria-hidden>
            <span className="bg-signal" style={{width:tested/groups.length*100+"%"}}/>
          </div>
          <p className="mt-2 text-xs text-fg-muted">Prior 30 days · {previous} of {groups.length} current workflows measured</p>
        </div>
        <div><div className="text-xs text-fg-muted">Coverage gaps</div>
          <strong className="font-display text-2xl">{gaps.length}</strong> · <span className="text-warn">{gaps.filter(g=>g.priority==="High").length} high priority</span>
        </div>
      </div>
      <p className="text-xs text-fg-muted">Measured means a linked scenario was graded. It does not establish a pass or confirm that the same tools ran.</p>
      <div className="flex flex-wrap items-center gap-2">
        {["All","Gaps","High priority",...(report.baseline?["New"]:[])].map(f=>
          <button key={f} disabled={saving} aria-pressed={filter===f} onClick={()=>{choose();setFilter(f);}}
            className={"rounded-lg px-3 py-2 text-xs font-medium "+(filter===f?"bg-signal/10 text-signal":"text-fg-muted hover:bg-ink-700")}>{f}</button>)}
        <select aria-label="Filter by agent" className="input sm:ml-auto sm:max-w-52" disabled={saving} value={agent}
          onChange={e=>{choose();setAgent(e.target.value);}}>
          <option value="">All agents</option>
          {Array.from(new Map(groups.map(g=>[g.agent_key,g.agent]))).map(([id,label])=><option key={id} value={id}>{label}</option>)}
        </select>
      </div>
      {!current ? <button className="btn-ghost" onClick={()=>{choose();setAgent("");setFilter("All");}}>No matches · Clear filters</button> :
      <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1.6fr)_minmax(18rem,1fr)]">
        <div className="card max-h-96 overflow-auto xl:max-h-[32rem]">
          <table className="w-full text-left text-xs tabular-nums">
            <thead className="sticky top-0 bg-ink-900 text-fg-muted"><tr>{["Workflow","Traces","Priority","30 days"].map(h=><th key={h} className="whitespace-nowrap p-3 font-medium">{h}</th>)}</tr></thead>
            <tbody>{visible.map(g=><tr key={g.ref} className={"border-t border-line "+(current.ref===g.ref?"bg-signal/10":"hover:bg-ink-700")}>
              <td><button className="w-full min-w-40 p-3 text-left" disabled={saving} aria-pressed={current.ref===g.ref} onClick={()=>choose(g.ref)}>
                <span className="font-medium">{g.title}</span>{fresh(g)&&<span className="ml-2 text-signal">New</span>}
                <span className="mt-1 block break-all text-fg-muted">{g.agent} · {g.tools} tools · {g.ref.slice(-5)}</span>
              </button></td>
              <td className="p-3">{g.count}</td><td className={"p-3 "+(g.priority==="High"?"text-warn":"text-fg-muted")}>{g.priority}</td>
              <td className={"p-3 "+(g.tested?"text-ok":"text-fg-muted")}>{g.tested?"Measured":"Gap"}</td>
            </tr>)}</tbody>
          </table>
        </div>
        <aside className="card space-y-4 p-4">
          <div><p className="break-words text-xs text-fg-muted">{current.agent} · {current.count} recent {report.baseline>0 && " · "+current.prior+" earlier"}</p>
            <h3 className="mt-1 font-semibold">{current.title}</h3></div>
          <p className="rounded-lg bg-ink-700 p-3 leading-relaxed">{current.instruction}</p>
          {current.seeds.map(s=>{
            const label=(audits.find(a=>a.id===s.audit)?.name??"Audit")+" · "+(s.enabled?"Enabled":"Disabled draft")+(!s.unchanged?" · Edited":"");
            return demo?<p key={s.audit}>{label}</p>:<Link key={s.audit} className="block text-signal" href={"/audits/"+encodeURIComponent(s.audit)}>{label} →</Link>;
          })}
          {!current.tested && (target ? <>
            <label className="block text-xs text-fg-muted">Matching audit
              <select className="input mt-1 w-full" disabled={saving} value={target.id} onChange={e=>{setDestination(e.target.value);setApproval("");}}>
                {available.map(a=><option key={a.id} value={a.id}>{a.name}</option>)}
              </select>
            </label>
            <label className="flex items-start gap-2 text-xs"><input type="checkbox" disabled={saving} checked={approved} onChange={e=>setApproval(e.target.checked?review:"")}/>I reviewed this scenario and approve saving a disabled draft.</label>
            <button disabled={!approved||saving||loading||!!error} className="btn-primary" onClick={save}>{saving?"Saving…":"Save disabled draft"}</button>
          </> : <p className="text-fg-muted">{current.seeds.length?"Review and enable the original scenario, then run Measure to update coverage.":"Link an audit to this agent to save a scenario."}</p>)}
        </aside>
      </div>}
    </>)}
  </section>;
}
