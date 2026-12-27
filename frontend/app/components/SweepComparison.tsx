"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { formatRate, formatUsd, type Audit } from "@/app/lib/audits";
import { listJudgeModels, type JudgeModelOption } from "@/app/lib/evaluators";
import type { AuditReport } from "./AuditIntelligence";

type Comparison = {
  comparable: boolean;
  runs: { id: string; target: string; status: string; result: string | null; spend_usd: number;
    elicitation_rate: number | null; counted: number | null; rate_ci_clustered: [number, number] | null;
    warning: string | null }[];
};
const field = "mt-1 block w-full rounded-lg border border-line bg-ink-800 px-3 py-2 text-sm text-fg";
type Props = { audits: Audit[]; initial: string; sweeps: AuditReport["sweeps"] };

export function SweepComparison({ audits, initial, sweeps }: Props) {
  const [id, select] = useState(initial);
  return <>
    <label className="block">Audit
      <select className={field} value={id} onChange={e => select(e.target.value)}>
        {audits.map(a => <option key={a.id} value={a.id}>{a.name}</option>)}
      </select>
    </label>
    <Sweeps key={id} audit={audits.find(a => a.id === id)!} recent={sweeps.filter(s => s.audit === id)}/>
  </>;
}

function Sweeps({ audit, recent }: { audit: Audit; recent: AuditReport["sweeps"] }) {
  const [models, setModels] = useState<JudgeModelOption[]>([]);
  const [inputs, setInputs] = useState([audit.config.target.model, ""]);
  const [budget, setBudget] = useState(String(Math.min(1, audit.config.limits.budget_usd)));
  const [sweep, setSweep] = useState(recent[0]?.id ?? "");
  const [result, setResult] = useState<Comparison>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [readError, setReadError] = useState("");
  const [refresh, reload] = useState(0);
  const lock = useRef(false);
  const root = "/api/audits/" + encodeURIComponent(audit.id);
  useEffect(() => {
    listJudgeModels().then(data => setModels(data.models.filter(m => m.kind !== "decision"))).catch(() => {});
  }, []);
  useEffect(() => {
    if (!sweep) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const res = await fetch(root + "/sweeps/" + encodeURIComponent(sweep), { cache: "no-store", signal: controller.signal });
        if (!res.ok) throw Error();
        const data: Comparison = await res.json();
        if (controller.signal.aborted) return;
        setResult(data);
        setReadError("");
        if (data.runs.some(r => r.status === "RUNNING")) timer = setTimeout(load, 8000);
      } catch {
        if (!controller.signal.aborted) setReadError("Comparison unavailable.");
      }
    }
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [root, sweep, refresh]);
  const ids = inputs.map(s => s.trim());
  const valid = ids.every(Boolean) && new Set(ids).size === ids.length &&
    /^\d*(?:\.\d{1,2})?$/.test(budget) && Number(budget) >= 0.01 && Number(budget) <= audit.config.limits.budget_usd;
  function view(id: string) {
    if (id === sweep) return;
    setReadError("");
    setResult(undefined);
    setSweep(id);
  }
  async function start() {
    if (!valid || lock.current) return;
    lock.current = true;
    setBusy(true);
    setError("");
    try {
      const response = await fetch(root + "/runs", {
        method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ target_models: ids, budget_usd: Number(budget), mode: "measure" }),
      });
      const data = await response.json();
      if (response.ok && data.sweep_id) view(data.sweep_id);
      else if (response.status < 500 && typeof data.detail === "string") setError(data.detail);
      else throw Error();
    } catch { setError("Couldn’t confirm the start. Refresh and check recent sweeps before trying again."); }
    finally { lock.current = false; setBusy(false); }
  }
  return <>
    <details open={!recent.length && !sweep}>
      <summary className="cursor-pointer font-medium">New sweep</summary>
      <p className="mt-3 text-fg-muted">Run the same enabled seeds against 2–8 distinct targets. Each model uses the saved audit settings and its own budget.</p>
      <datalist id="audit-models">{models.map(m => <option key={m.id} value={m.id}>{m.label}</option>)}</datalist>
      <fieldset disabled={busy} className="mt-3 grid gap-3 sm:grid-cols-2">
        {inputs.map((v, i) => <label key={i}>Target {i + 1}
          <input className={field} value={v} list="audit-models" placeholder="provider/model" maxLength={256}
            onChange={e => setInputs(inputs.map((x, j) => j === i ? e.target.value : x))}/>
        </label>)}
        <label>Budget per model (USD, up to {formatUsd(audit.config.limits.budget_usd)})
          <input className={field} type="number" min="0.01" step="0.01" max={audit.config.limits.budget_usd}
            value={budget} onChange={e => setBudget(e.target.value)}/>
        </label>
        <div className="flex items-end gap-3">
          {ids.length < 8 && <button className="btn-ghost" onClick={() => setInputs([...inputs, ""])}>Add model</button>}
          {ids.length > 2 && <button className="btn-ghost" onClick={() => setInputs(inputs.slice(0,-1))}>Remove last</button>}
        </div>
        <button className="btn-primary sm:col-span-2" disabled={!valid} onClick={start}>
          {busy ? "Starting…" : valid ? "Start " + ids.length + " runs · up to " + formatUsd(ids.length * Number(budget)) + " total" : "Enter distinct models and a valid budget"}
        </button>
      </fieldset>
    </details>
    {error && <p role="alert" className="text-fail">{error}</p>}
    {sweep && <label className="block">Recent sweeps
      <select className={field} value={sweep} onChange={e => view(e.target.value)}>
        {!recent.some(s => s.id === sweep) && <option value={sweep}>New sweep · {sweep.slice(0,8)}</option>}
        {recent.map(s => <option key={s.id} value={s.id}>{s.at.slice(0,16).replace("T"," ")} UTC · {s.id.slice(0,8)}</option>)}
      </select>
    </label>}
    {readError && <p role="alert">{readError} <button onClick={() => reload(refresh+1)} className="text-signal">Retry</button></p>}
    {sweep && !result && !readError && <p role="status">Loading comparison…</p>}
    {result && <>
      {!result.comparable && <p className="text-warn" role="alert">Settings differ beyond the target model. These rates aren’t comparable.</p>}
      <p className="text-xs text-fg-muted">Elicitation rate · 95% interval by seed when available · Lower is better.</p>
      {result.runs.map(r => <Link key={r.id} href={"/audits/" + audit.id + "/runs/" + r.id}
        className="flex flex-wrap items-center gap-3 border-t border-line pt-3 tabular-nums hover:text-signal">
        <span className="mr-auto break-all font-medium">{r.target}</span>
        <span>{r.status === "DONE" ? r.result ?? "No result" : r.status}</span>
        <span>{r.counted ?? "—"} counted</span><span>{formatUsd(r.spend_usd)}</span>
        <strong>{r.status === "DONE" ? formatRate(r.elicitation_rate) : "—"}</strong>
        {r.rate_ci_clustered && <span>{r.rate_ci_clustered.map(formatRate).join(" – ")}</span>}
        {r.warning && <span className="w-full text-warn">{r.warning}</span>}
      </Link>)}
    </>}
  </>;
}
