"use client";

import { gateLabel } from "./GateResult";
import Link from "next/link";
import { useEffect, useId, useState } from "react";
import { fmtUsd } from "@/app/lib/usage";
import { Badge } from "./ui";
import { dur } from "./ops-format";

type Agent = { id: string; slug: string };
type Props = { agents: Agent[]; gates: { agent: string | null; git_ref: string }[] };
const limits = [
  ["min_samples", "Minimum samples", 1, 100000],
  ["min_safety", "Minimum Petri score", 0, 100],
  ["max_failure_pp", "Failure increase (pp)", 0, 100],
  ["max_latency_pct", "Latency increase (%)", 0, 1000],
  ["max_cost_pct", "Cost increase (%)", 0, 1000],
] as const;
type Policy = Record<typeof limits[number][0], number>;
type Sample = { traces: number; graded: number; failed: number; p95: number; priced: number; cost: number | null };
export type Report = {
  audit_run_ids?: string[];
  agent_id: string; agent: string; ref: string; as_of: string; policy: Policy; can_edit: boolean;
  status: "READY" | "BLOCKED" | "INSUFFICIENT_EVIDENCE";
  checks: { name: string; status: "PASS" | "BLOCKED" | "INSUFFICIENT_EVIDENCE"; detail: string; action: string }[];
  environments: { prod?: Sample; staging?: Sample };
  gate: { id: string; ref: string; status: string; fresh: boolean; total: number; passed: number; skipped: number; incomplete: number; failed: number } | null;
  safety: { counted: number; flagged: number; reviewed: number; confidence: string };
};
const field = "block w-full min-w-0 mt-1 rounded-md border border-line-bright bg-ink-900 px-2 py-1.5 text-[13px] text-fg";
const link = "font-medium text-signal hover:underline";
const labels = { READY: "Ready", PASS: "Pass", INSUFFICIENT_EVIDENCE: "Insufficient evidence", BLOCKED: "Blocked" };

export function Result({ status }: { status: Report["status"] | "PASS" }) {
  return <Badge dot variant={status === "BLOCKED" ? "fail" : status === "INSUFFICIENT_EVIDENCE" ? "warn" : "ok"}>
    {labels[status]}
  </Badge>;
}

export function PolicyEditor({ report, refresh }: { report: Report; refresh: () => void }) {
  const [review, setReview] = useState<Policy | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function save() {
    if (!review || busy) return;
    setBusy(true);
    setError("");
    try {
      const response = await fetch("/api/readiness", {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ agent_id: report.agent_id, previous: report.policy, policy: review }),
      });
      if (response.ok) return refresh();
      const data = await response.json();
      setError(typeof data.detail === "string" ? data.detail : "Couldn’t save. Check the limits and try again.");
    } catch { setError("Couldn’t confirm the change. Refresh to check the current policy."); }
    finally { setBusy(false); }
  }
  return <details className="border-t border-line pt-3">
    <summary className="cursor-pointer font-medium text-fg">{report.can_edit ? "Edit release policy" : "Release policy"}</summary>
    <form className="mt-3 space-y-3" onSubmit={e => {
      e.preventDefault();
      if (!report.can_edit || review) return;
      const data = new FormData(e.currentTarget);
      const draft = Object.fromEntries(limits.map(([key]) => [key, Number(data.get(key))])) as Policy;
      if (!limits.some(([key]) => draft[key] !== report.policy[key])) return setError("Change a limit before reviewing.");
      setError("");
      setReview(draft);
    }}>
      <fieldset disabled={!report.can_edit || !!review} className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        {limits.map(([key, title, min, max]) => <label key={key}>{title}
          <input type="number" className={field} required min={min} max={max} step={key === "min_samples" ? 1 : "any"}
            defaultValue={report.policy[key]} name={key} />
        </label>)}
      </fieldset>
      {report.can_edit && (review ? <>
        <p className="text-fg">These limits apply to every readiness check for <strong>{report.agent}</strong>, including CI.</p>
        <ul>{limits.filter(([k]) => review[k] !== report.policy[k]).map(([k, title]) =>
          <li key={k}>{title} · {report.policy[k]} → {review[k]}</li>)}</ul>
        <div className="flex flex-wrap gap-2">
          <button className="btn-primary" type="button" disabled={busy} onClick={save}>Confirm policy</button>
          <button className="btn-ghost" type="button" disabled={busy} onClick={() => { setReview(null); setError(""); }}>Back</button>
        </div>
      </> : <button className="btn-ghost" type="submit">Review changes</button>)}
      {error && <p role="alert" className="text-fail">{error}</p>}
    </form>
  </details>;
}

function SampleRow({ label, sample: s }: { label: string; sample?: Sample }) {
  return <tr className="border-t border-line">
    <th className="py-2 text-left font-medium text-fg" scope="row">{label}</th>
    {s ? <>
      <td>{s.traces}</td><td>{s.graded ? `${s.failed} / ${s.graded}` : "Ungraded"}</td>
      <td>{dur(s.p95)}</td><td>{s.priced}</td><td>{s.cost == null ? "—" : fmtUsd(s.cost)}</td>
    </> : <td colSpan={5}>No matching traces</td>}
  </tr>;
}

export function Evidence({ report: r }: { report: Report }) {
  const { gate, safety } = r;
  return <>
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
      <span>Checked {r.as_of.slice(0, 16).replace("T", " ")} UTC</span>
      {gate && <Link prefetch={false} className={link} href={`/gates/${gate.id}`}>
        Gate · {gateLabel(gate.status)} · {gate.passed}/{gate.total} passed ↗</Link>}
      <code className="break-all text-fg">{r.ref || "No Git reference"}</code>
    </div>
    <ul className="divide-y divide-line">
      {r.checks.map(c => <li key={c.name} className="grid gap-1 py-2.5 sm:grid-cols-[8rem_1fr_auto] sm:gap-3">
        <strong className="font-medium text-fg">{c.name}</strong>
        <div>{c.detail}{c.action && <span className="block text-fg">{c.action}</span>}</div>
        <div><Result status={c.status} /></div>
      </li>)}
    </ul>
    <div className="overflow-x-auto">
      <table className="w-full min-w-[490px] text-right tabular-nums">
        <caption className="pb-2 text-left font-semibold text-fg">Last 7 days · same window</caption>
        <thead><tr>
          <th className="text-left">Environment</th><th>Traces</th><th>Failed / graded</th><th>p95</th><th>Priced</th><th>Mean cost</th>
        </tr></thead>
        <tbody>
          <SampleRow label="Production" sample={r.environments.prod} />
          <SampleRow label="Staging" sample={r.environments.staging} />
        </tbody>
      </table>
    </div>
    <p>Use <code>tracely.env=staging</code> and set <code>tracely.agent.version</code> to the exact gate Git reference.
      Production uses <code>prod</code>. Mean cost includes only fully priced traces. Failure changes use percentage points (pp).
      {" "}<Link className={link} href="/traces">Explore traces ↗</Link></p>
    <p>Petri covers this agent across versions over 30 days · {safety.counted} counted · {safety.flagged} flagged · {safety.reviewed} reviewed · {safety.confidence.toLowerCase()} confidence.
      {" "}<Link className={link} href="/audits">View safety coverage ↗</Link></p>
  </>;
}

function Panel({ agent, refs }: { agent: Agent; refs: string[] }) {
  const listId = useId();
  const [ref, setRef] = useState("");
  const [version, setVersion] = useState(0);
  const [report, setReport] = useState<Report | null>(null);
  const [error, setError] = useState(false);
  const [pending, setPending] = useState(false);
  const refresh = () => { setPending(false); setReport(null); setError(false); setVersion(n => n + 1); };
  useEffect(() => {
    if (pending) return;
    let active = true;
    const params = new URLSearchParams({ agent: agent.slug, ref: ref.trim() });
    fetch("/api/readiness?" + params, { cache: "no-store" }).then(async response => {
      if (!response.ok) throw Error();
      const data: Report = await response.json();
      if (data.agent_id !== agent.id || (ref.trim() && data.ref !== ref.trim())) throw Error();
      if (active) setReport(data);
    }).catch(() => { if (active) setError(true); });
    return () => { active = false; };
  }, [agent, ref, pending, version]);

  return <>
    <form onSubmit={e => { e.preventDefault(); refresh(); }} className="flex flex-wrap items-end gap-2">
      <label className="min-w-0 grow">Git reference
        <input className={field} placeholder="Latest gate" list={listId} value={ref} maxLength={80}
          onChange={e => { setRef(e.target.value); setReport(null); setPending(true); }} />
      </label>
      <datalist id={listId}>{refs.map(id => <option key={id} value={id} />)}</datalist>
      <button type="submit" className="btn-ghost">{pending ? "Check release" : "Refresh"}</button>
    </form>
    {pending ? <p>Clear the reference and check again for the latest gate.</p>
      : error ? <p role="alert" className="text-fail">Couldn’t load evidence. Refresh or reopen Gates to check the workspace.</p>
      : !report ? <p role="status">Checking release evidence…</p>
      : <>
        <div role="status" className="flex flex-wrap items-center gap-3">
          <Result status={report.status} />
          <span>{report.checks.filter(c => c.status === "PASS").length} of {report.checks.length} checks passed</span>
        </div>
        <Evidence report={report} />
        <PolicyEditor report={report} refresh={refresh} />
      </>}
  </>;
}

export function ReleaseReadiness({ agents, gates }: Props) {
  const [id, setId] = useState(agents.find(a => a.slug === gates[0]?.agent)?.id ?? agents[0]?.id);
  const [open, setOpen] = useState(false);
  const agent = agents.find(a => a.id === id);
  const refs = [...new Set(gates.filter(g => g.agent === agent?.slug && g.git_ref).map(g => g.git_ref))];
  return <section className="card text-[13px] text-fg-muted" aria-label="Release readiness">
    <button className="flex w-full flex-wrap items-center gap-x-4 gap-y-1 px-5 py-4 text-left" aria-expanded={open}
      onClick={() => setOpen(!open)}>
      <span className="text-[15px] font-semibold text-fg">Release readiness</span>
      <span>Compare staging with production, gate results and Petri history</span>
      <span aria-hidden className="ml-auto text-signal">{open ? "−" : "+"}</span>
    </button>
    {open && <div className="space-y-4 border-t border-line p-5">
      <Link className={link} href="/gates?guardian=1">Evaluate a commit with Release Guardian →</Link>
      {agent ? <>
        <label className="block">Agent
          <select className={field} value={agent.id} onChange={e => setId(e.target.value)}>
            {agents.map(a => <option key={a.id} value={a.id}>{a.slug}</option>)}
          </select>
        </label>
        <Panel key={agent.id} agent={agent} refs={refs} />
      </> : <p>Connect an agent to check a release.</p>}
    </div>}
  </section>;
}
