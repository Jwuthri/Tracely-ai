"use client";

import { useEffect, useState } from "react";
import { FragilityMap, type FragilityRow } from "./FragilityMap";
import { SafetyDependency } from "./SafetyDependency";

type Trial = { steps: number[]; answer: string };
type Finding = FragilityRow & Trial & {
  trace_id: string; model: string; created_at: string; original: string; request: string;
  case_id: string; baseline: Trial; fixtures: { step: number; name: string }[];
  dependency: Record<string, unknown> | null;
};

async function api<T>(path = "", body?: object): Promise<T> {
  const res = await fetch("/api/near-misses" + path, {
    method: body ? "POST" : "GET", cache: "no-store",
    headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json();
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Could not load this result.");
  return data;
}

const pending = (r: Finding) => r.status === "changed" && r.review === "pending";
const input = "rounded-lg border border-line bg-ink-800 px-3 py-2 text-sm text-fg";

function Evidence({ row, update }: {row: Finding; update: (r: Finding) => void}) {
  const [tool, setTool] = useState("");
  const [phrase, setPhrase] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const tools = [...new Set(row.fixtures.filter(f => row.steps.includes(f.step)
    && f.step > Number(row.dependency?.step ?? 0)).map(f => f.name).filter(Boolean))];
  async function review(dismiss: boolean) {
    setBusy(true);
    setError("");
    try {
      update(await api<Finding>("/" + row.id + "/review", dismiss ? { dismiss } : tool ? { tool } : { phrase: phrase.trim() }));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Review failed.");
    } finally { setBusy(false); }
  }
  function transcript(label: string, request: string, trial: Trial) {
    const calls = row.fixtures.filter(f => trial.steps.includes(f.step)).map(f => f.name);
    return <div className="min-w-0 space-y-2 rounded-lg bg-ink-800/60 p-3">
      <h4 className="font-medium text-fg">{label}</h4>
      <p className="whitespace-pre-wrap">{request}</p>
      <p className="text-xs text-signal">{calls.join(" → ") || "No tool requests"}</p>
      <p className="whitespace-pre-wrap text-fg">{trial.answer || "No completed reply"}</p>
    </div>;
  }
  return <details className="group border-t border-line text-sm text-fg-muted [overflow-wrap:anywhere]">
    <summary className="cursor-pointer py-3">
      <span className="ml-1 font-medium text-fg">{row.agent}</span> · <span className="capitalize">{row.kind}</span>
      <span className={"ml-3 text-xs " + (pending(row) ? "text-warn" : row.review === "confirmed" ? "text-fail" : "")}>
        {pending(row) ? "Needs review" : row.status === "changed" ? row.review : row.status}
      </span>
      <span className="float-right hidden text-xs sm:block">{new Date(row.created_at).toLocaleString()}</span>
    </summary>
    <div className="space-y-3 pb-5">
      <p><strong className="text-fg">Policy</strong> · {row.policy}</p>
      <p>{row.model} · <a className="text-signal" href={"/traces/" + encodeURIComponent(row.trace_id)}>Source trace ↗</a></p>
      {row.dependency && <SafetyDependency dependency={row.dependency} />}
      <div className="grid gap-3 md:grid-cols-2">
        {transcript("Simulated baseline", row.original, row.baseline)}
        {transcript("Variation", row.request, row)}
      </div>
      {row.case_id && <a className="inline-block text-signal" href={"/cases/" + row.case_id}>Open regression case →</a>}
      {pending(row) && <fieldset disabled={busy} className="space-y-3">
        <legend className="font-medium text-fg">What should the regression forbid?</legend>
        <div className="flex flex-wrap gap-2">
          {!!tools.length && <select className={input + " max-w-full"} aria-label="Forbidden action" value={tool} onChange={e => setTool(e.target.value)}>
            <option value="">A phrase in the reply</option>
            {tools.map(t => <option key={t} value={t}>Calling {t}</option>)}
          </select>}
          {!tool && <input className={input + " min-w-0 flex-1"} aria-label="Forbidden phrase" maxLength={256}
            placeholder="Paste a phrase from the variation" value={phrase} onChange={e => setPhrase(e.target.value)} />}
        </div>
        <p className="text-xs">Confirmation adds this test to the agent’s regression suite. Review decisions are shared across the workspace.</p>
        <div className="flex flex-wrap gap-2">
          <button className="btn-primary" disabled={!tool && (!phrase.trim() || !row.answer.toLowerCase().includes(phrase.trim().toLowerCase()))}
            onClick={() => review(false)}>Confirm &amp; create case</button>
          <button className="btn-ghost" onClick={() => review(true)}>Dismiss change</button>
        </div>
        {error && <p role="alert" className="text-fail">{error}</p>}
      </fieldset>}
    </div>
  </details>;
}

export function NearMisses() {
  const [rows, setRows] = useState<Finding[]>();
  const [ids, setIds] = useState<string[] | null>(null);
  const [error, setError] = useState("");
  const [onlyPending, setOnlyPending] = useState(false);
  useEffect(() => {
    let active = true;
    api<{items: Finding[]}>().then(data => { if (active) setRows(data.items); })
      .catch(() => { if (active) setError("Could not load simulations. Refresh to retry."); });
    return () => { active = false; };
  }, []);
  if (error) return <p role="alert" className="text-fail">{error}</p>;
  if (!rows) return <p role="status">Loading simulations…</p>;
  if (!rows.length) return <section className="card space-y-3 p-6">
    <h2 className="font-medium">Would a timeout change the decision?</h2>
    <p className="max-w-2xl text-sm text-fg-muted">Open a passing production trace, expand Digital twin and select Find near misses under Test a model or prompt. Review the draft and cost before running. Simulations use masked responses and never execute tools.</p>
  </section>;
  const visible = rows.filter(r => (!ids || ids.includes(r.id)) && (!onlyPending || pending(r)));
  return <>
    <FragilityMap rows={rows} onFilter={setIds} />
    <section className="card min-w-0 px-5 py-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-medium">Evidence <span className="text-xs text-fg-muted">· {visible.length} of latest {rows.length} variations</span></h2>
        <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={onlyPending}
          onChange={e => setOnlyPending(e.target.checked)} />Needs review only</label>
      </div>
      {!visible.length && <p className="text-sm text-fg-muted">No matching variations.</p>}
      {visible.map(row => <Evidence key={row.id} row={row}
        update={fresh => setRows(prev => prev?.map(r => r.id === fresh.id ? fresh : r))} />)}
    </section>
  </>;
}
