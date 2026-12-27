"use client";

import { useState } from "react";
import type { EvaluatorConfig, EvaluatorLevel } from "../lib/evaluators";
import { fmtUsd } from "../lib/usage";

type Cell = { verdict: string; value: number | null; output: string; comment: string };
type Row = {
  trace_id: string; span_id: string; thread_id: string; preview: string; human: string | null;
  before: Cell | null; after?: Cell;
};
type Sample = {
  sample: string; rows: Row[]; estimated_usd: number | null; grades: number; models: string[];
};

function change(row: Row) {
  const a = row.before?.verdict;
  const b = row.after?.verdict;
  if (row.human === "PASS" && b === "FAIL") return "False positive vs your label";
  if (row.human === "FAIL" && b === "PASS") return "Missed failure vs your label";
  if (a === "PASS" && b === "FAIL") return "New failure";
  if (a === "FAIL" && b === "PASS") return "New pass";
  return "";
}

function Grade({ cell }: { cell?: Cell | null }) {
  if (!cell) return <span className="text-fg-muted">—</span>;
  return <span className="min-w-0 [overflow-wrap:anywhere]">
    <b className={cell.verdict === "PASS" ? "text-ok" : cell.verdict === "FAIL" ? "text-fail" :
      cell.verdict === "INFO" ? "text-fg" : "text-warn"}>{cell.verdict.replace("_", " ")}</b>
    {cell.value !== null && <span className="ml-1.5 tabular-nums">{Number(cell.value.toFixed(3))}</span>}
    {cell.output && <span className="block text-fg-muted">{cell.output}</span>}
  </span>;
}

export function EvaluatorPlayground({ evaluatorId, kind, level, draft, versions }: {
  versions?: [number, number];
  evaluatorId?: string; kind: string; level: EvaluatorLevel; draft: () => EvaluatorConfig;
}) {
  const [left, right] = versions ? versions.map(v => "v" + v) : ["Recorded", "Draft"];
  const runLabel = versions ? "Run both versions" : "Run draft";
  const [limit, setLimit] = useState(3);
  const [busy, setBusy] = useState(false);
  const [sample, setSample] = useState<Sample | null>(null);
  const [error, setError] = useState("");
  const ran = Boolean(sample?.rows[0]?.after);
  const isJudge = kind === "llm_judge";
  const conversations = level === "CONVERSATION";

  async function request(run: boolean) {
    setBusy(true);
    setError("");
    try {
      const config = draft();
      const res = await fetch("/api/evaluators/playground", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          evaluator_id: evaluatorId, kind, level, limit, config, versions,
          ...(run && sample ? { sample: sample.sample, trace_ids: sample.rows.map(r => r.trace_id) } : {}),
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Check the draft and estimate again.");
      setSample(data);
    } catch (e) {
      setSample(null);
      setError(e instanceof Error && !(e instanceof SyntaxError) ? e.message : "Couldn’t load the sample. Check the configuration and try again.");
    } finally {
      setBusy(false);
    }
  }

  return <div className="space-y-3 pt-3 text-xs leading-relaxed">
    <p className="text-fg-muted">{versions ? "Test both saved versions on the same sample without replacing scores." :
      "Try this draft without saving or replacing scores."} The sample uses recent workspace
      {conversations ? " conversations" : " traces"} across all agents and environments.
      {!conversations && level !== "AGENT_RUN" && " Only the first eligible step per trace is checked."}
      {isJudge && " Prerequisites use recorded scores."}</p>
    <div className="flex flex-wrap items-center gap-2">
      <select className="rounded-md border border-line bg-ink-800 px-2 py-1" aria-label="Sample size" value={limit}
        disabled={busy} onChange={e => { setLimit(Number(e.target.value)); setSample(null); setError(""); }}>
        {[1, 3, 5].map(n => <option key={n} value={n}>{n} recent {conversations ? "conversation" : "trace"}{n > 1 ? "s" : ""}</option>)}
      </select>
      <button type="button" onClick={() => request(false)} disabled={busy}
        className="rounded-md border border-line px-3 py-1 text-signal hover:bg-ink-700 disabled:opacity-50">
        {sample ? "Refresh sample" : "Preview & estimate"}
      </button>
      {busy && <span role="status" className="text-fg-muted">Working…</span>}
    </div>
    {error && <p role="alert" className="text-fail">{error}</p>}
    {sample && (sample.rows.length === 0 ? <p role="status">No traces to sample in this workspace yet.</p> : <>
      <div role="status" className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-medium">{ran && versions && right + " · "}{ran ? [
          [sample.rows.filter(r => r.after?.verdict === "PASS").length, "passed"],
          [sample.rows.filter(r => r.after?.verdict === "FAIL").length, "failed"],
          [sample.rows.filter(r => !["PASS", "FAIL"].includes(r.after!.verdict)).length, "without verdict"],
        ].map(([n, label]) => n + " " + label).join(" · ")
          : !isJudge ? "Structural check · Free"
          : sample.grades === 0 ? "No model calls expected"
          : sample.estimated_usd === null ? "Price unavailable · charges may apply"
          : (versions ? "Estimated cost for both versions " : "Estimated cost ") + fmtUsd(sample.estimated_usd)}</span>
        {!ran && <button type="button" disabled={busy} onClick={() => request(true)}
          className="btn-primary">{runLabel}</button>}
      </div>
      {!ran && isJudge && sample.grades > 0 && <p className="break-words text-fg-muted">
        {runLabel} sends {sample.grades} {sample.grades === 1 ? "item" : "items"} to {sample.models.join(", ")} using your workspace key.
        Actual charges can vary with output length, retries and fallback models.
      </p>}
      <div className="grid grid-cols-[1fr_1fr_1fr] gap-2 text-fg-muted">
        <span>Sample</span><span>{left}</span><span>{right}</span>
      </div>
      {sample.rows.map((r, index) => <div key={r.trace_id} className="border-t border-line pt-2">
        <div className="grid grid-cols-[1fr_1fr_1fr] gap-2">
          <a className="truncate text-signal hover:underline" target="_blank" rel="noopener noreferrer"
            href={(conversations ? "/sessions/" : "/traces/") + encodeURIComponent(conversations ? r.thread_id : r.trace_id)}>
            {conversations ? "Thread" : "Trace"} {index + 1} ↗
          </a>
          <Grade cell={r.before} /><Grade cell={r.after} />
        </div>
        {r.preview && <p className="line-clamp-2 text-fg-muted [overflow-wrap:anywhere]">{r.preview}</p>}
        {r.human && <p className="text-fg-muted">Your label · {r.human}</p>}
        {change(r) && <p className="font-medium text-warn">{change(r)}</p>}
        {r.after && (r.before?.comment || r.after.comment) && <details className="mt-1 text-fg-muted">
          <summary className="cursor-pointer hover:text-fg">Reasons</summary>
          {r.before?.comment && <p className="[overflow-wrap:anywhere]">{left} · {r.before.comment}</p>}
          {r.after.comment && <p className="[overflow-wrap:anywhere]">{right} · {r.after.comment}</p>}
        </details>}
      </div>)}
    </>)}
  </div>;
}
