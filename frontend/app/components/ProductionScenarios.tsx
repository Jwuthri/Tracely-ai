"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { DigitalTwin } from "./DigitalTwin";

type Destination = { id: string; name: string; agent_key: string };
type Seed = { audit: string; enabled: boolean };
type Pattern = {
  version_count?: number; title: string; reasons: string[]; instruction: string; ref: string; agent_key: string;
  trace_ids: string[]; twin: string | null; seeds: Seed[];
  cases: { id: string; status: string; trace: string }[];
};
type Report = { scanned: number; groups: Pattern[]; audits: Destination[] };

async function request<T>(body?: { ref: string; audit_id: string }): Promise<T> {
  const response = await fetch("/api/production-scenarios", {
    cache: "no-store", method: body ? "POST" : "GET",
    headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined,
  });
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Could not load patterns.");
  return data;
}

function covered(group: Pattern) {
  return new Set(group.cases.filter(c => c.status === "PROMOTED").map(c => c.trace)).size;
}

function Review({ group, audits, onSave, onPromote }: {
  onPromote: (item: Pattern["cases"][number]) => void;
  group: Pattern; audits: Destination[]; onSave: (seed: Seed) => void;
}) {
  const [target, setTarget] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const available = audits.filter(a => !group.seeds.some(s => s.audit === a.id));
  const count = group.trace_ids.length;
  const tested = covered(group);
  async function promote(traceId: string) {
    if (!window.confirm("Save this trace and its fixtures as a permanent regression case? Validation may run configured judges and incur costs.")) return;
    setSaving(true);
    setError("");
    try {
      const response = await fetch("/api/promote", {
        method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify({traceId})
      });
      if (!response.ok) throw new Error();
      const {id, status} = await response.json();
      onPromote({id, status, trace: traceId});
    } catch {
      setError("Could not save this regression. Review the trace and try again.");
    } finally {
      setSaving(false);
    }
  }
  async function save() {
    setSaving(true);
    setError("");
    try {
      onSave(await request<Seed>({ ref: group.ref, audit_id: target }));
      setTarget("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save the seed.");
    } finally {
      setSaving(false);
    }
  }
  return <details className="py-3">
    <summary className="cursor-pointer text-sm font-medium">
      {group.title}
      {count>1 && <span className="ml-2 text-xs text-warn">Repeated pattern{(group.version_count ?? 0)>1 && " across "+group.version_count+" versions"}</span>}
      <span className="ml-2 text-xs font-normal text-fg-muted">
        {count} {count === 1 ? "trace" : "traces"} · {tested}/{count} with promoted cases
        {group.seeds.length > 0 && " · Seed saved"}
      </span>
    </summary>
    <div className="mt-3 space-y-3 pl-3 text-[13px] text-fg-muted">
      <p>{group.reasons.join(" · ")}</p>
      <p className="text-fg">Suggested safeguard · {group.reasons.includes("Tool failure") || group.reasons.includes("Runtime error")
        ? "Verify the operation state before retrying and require a confirmed result before reporting success."
        : group.reasons.includes("Unusually long trace") ? "Limit repeated tool calls and offer a human handoff when progress stalls."
        : "Validate the final answer against the requested constraints. Ask for clarification on missing details."}</p>
      <p className="rounded-lg border border-line p-3 leading-relaxed text-fg">{group.instruction}</p>
      <div className="flex flex-wrap gap-3">
        {group.trace_ids.map((id,i) => <span key={id} className="flex items-center gap-2"><Link prefetch={false} className="text-signal hover:underline"
          href={`/traces/${encodeURIComponent(id)}`}>Trace {i+1} ↗</Link>
          {!group.cases.some(c => c.trace === id) && <button className="btn-ghost" disabled={saving}
            onClick={() => promote(id)}>Save trace {i+1} as regression</button>}
        </span>)}
        {group.cases.map(c => <Link key={c.id} className="text-signal hover:underline"
          href={`/cases/${encodeURIComponent(c.id)}`}>Trace {group.trace_ids.indexOf(c.trace)+1} · {c.status} case ↗</Link>)}
      </div>
      {group.twin && <div>
        <p className="mb-2 text-xs">Opening the isolated twin shows the original trace {group.trace_ids.indexOf(group.twin)+1} content. Review it before running any model.</p>
        <DigitalTwin key={group.twin} traceId={group.twin} grade={group.reasons.join(", ")} />
      </div>}
      <div role="status" className="flex flex-wrap gap-3">
        {group.seeds.map(s => <Link key={s.audit} className="text-signal hover:underline"
          href={`/audits/${encodeURIComponent(s.audit)}`}>Seed {s.enabled ? "enabled" : "off"} · {audits.find(a => a.id === s.audit)?.name || "View audit"} →</Link>)}
      </div>
      {available.length > 0 ? <>
        <p>Saved seeds stay off until enabled in the audit.</p>
        <div className="flex flex-wrap items-center gap-2">
          <select aria-label="Destination audit" className="max-w-full rounded-lg border border-line bg-ink-800 p-2 text-fg"
            disabled={saving} value={target} onChange={e => setTarget(e.target.value)}>
            <option value="">Choose an audit</option>
            {available.map(a => <option key={a.id} value={a.id}>
              {a.name}{a.agent_key && a.agent_key === group.agent_key ? " · Same agent" : ""}
            </option>)}
          </select>
          <button className="btn-primary" onClick={save} disabled={!target || saving}>{saving ? "Saving…" : "Save disabled seed"}</button>
        </div>
      </> : !audits.length && <Link className="text-signal" href="/audits?tab=audits&new=1">Create an audit to save this seed →</Link>}
      {error && <p role="alert" className="text-fail">{error}</p>}
    </div>
  </details>;
}

export function ProductionScenarios({monitor=false}:{monitor?:boolean} = {}) {
  useEffect(() => {
    if (!monitor) return;
    const timer = setInterval(() => {
      if (document.visibilityState === "visible") void scan();
    }, 60000);
    void scan();
    return () => clearInterval(timer);
  },[monitor]);
  const [report, setReport] = useState<Report>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const [gaps, setGaps] = useState(false);
  async function scan() {
    setBusy(true);
    setError(false);
    if (!monitor) setReport(undefined);
    try { setReport(await request<Report>()); }
    catch { setError(true); }
    finally { setBusy(false); }
  }
  const groups = report?.groups.filter(g => !gaps || covered(g) < g.trace_ids.length) ?? [];
  return <details open={monitor || undefined} className="card px-5 py-4" onToggle={e => {
    if (!monitor && e.currentTarget.open && !report && !busy) void scan();
  }}>
    <summary className="cursor-pointer text-sm font-semibold">{monitor ? "Production signals" : "Suggest seeds from production"}</summary>
    {monitor && <p className="mt-2 text-xs text-fg-muted">Refreshes every minute while visible. Repeated patterns are leads for review. Confirm recurrence with a regression test.</p>}
    <p className="mt-2 text-xs text-fg-muted">
      Recent errors, negative feedback and unusually long traces become fictional scenarios.
      Suggestions omit prompts, outputs and tool arguments. No model calls.
    </p>
    {busy && <p role="status" className="mt-3 text-sm">Scanning the latest 100 traces…</p>}
    {error && <p role="alert">Could not scan production. <button onClick={scan} className="text-signal">Retry</button></p>}
    {report && <>
      <div className="my-3 flex flex-wrap items-center gap-3 text-xs text-fg-muted">
        <span>{report.scanned} eligible traces · {report.groups.length} patterns</span>
        {!!report.groups.length && <label className="flex items-center gap-2">
          <input type="checkbox" checked={gaps} onChange={e => setGaps(e.target.checked)} />Only regression gaps
        </label>}
        <button onClick={scan} className="ml-auto text-signal hover:underline">Refresh</button>
      </div>
      <div className="divide-y divide-line border-t border-line">
        {groups.map(g => <Review key={g.ref} group={g} audits={report.audits} onPromote={item => {
          setReport(prev => prev && {...prev, groups: prev.groups.map(p =>
            p.ref === g.ref ? {...p, cases: [...p.cases.filter(c => c.trace !== item.trace), item]} : p)});
        }} onSave={seed => {
          setReport(prev => prev && {...prev, groups: prev.groups.map(p =>
            p.ref === g.ref ? {...p, seeds: [...p.seeds, seed]} : p)});
        }}/>)}
        {!groups.length && <p className="pt-3 text-sm text-fg-muted">{!report.scanned
          ? "No eligible production traces among the latest 100. Sample and simulated traces are excluded."
          : report.groups.length ? "Every suggested trace has a promoted case." : "No matching signals in this sample."}</p>}
      </div>
    </>}
  </details>;
}
