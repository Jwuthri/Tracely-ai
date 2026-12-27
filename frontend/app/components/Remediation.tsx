"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { finalPath, formatUsd, type RolloutDetail } from "@/app/lib/audits";

const outcomes = {
  running: "Comparing two prompts…",
  inconclusive: "Inconclusive. Check for a missing baseline failure, disputed grades or unfinished runs.",
  reproduced: "The behaviour appeared with both prompts. Revise the change and test again.",
  not_reproduced: "The behaviour appeared only with the original prompt. Repeat across more seeds before adopting this change.",
};

type Arm = { id: string; verdict: string; status: string; disputed: boolean; spend_usd: number };
type Report = {
  audit_id: string;
  outcome: "not_run" | keyof typeof outcomes;
  addition?: string;
  arms: Partial<Record<"baseline" | "candidate", Arm>>;
};

function Results({ report }: { report: Report }) {
  if (report.outcome === "not_run") return null;
  return <section className="space-y-2 rounded-lg bg-ink-800 p-3">
    <p role="status" className="font-medium text-fg">{outcomes[report.outcome]}</p>
    {report.addition && <p className="whitespace-pre-wrap">Tested addition · {report.addition}</p>}
    <div className="grid gap-2 sm:grid-cols-2">
      {(["baseline", "candidate"] as const).map(key => {
        const arm = report.arms[key];
        return arm && <Link key={key} className="rounded border border-line px-3 py-2 hover:border-line-bright"
          href={`/audits/${report.audit_id}/runs/${arm.id}`}>
          <span className="block font-medium text-signal">{key === "baseline" ? "Original" : "Proposed"} run ↗</span>
          {arm.verdict || arm.status}{arm.disputed && " · disputed"} · {formatUsd(arm.spend_usd)}
        </Link>;
      })}
    </div>
  </section>;
}

async function request(url: string, payload?: {addition: string; budget_usd: number}): Promise<Report> {
  const r = await fetch(url, {
    cache: "no-store", method: payload ? "POST" : "GET",
    headers: {"Content-Type":"application/json"}, body: JSON.stringify(payload),
  });
  const data = await r.json();
  if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Could not load the experiment. Check the budget and prompt.");
  return data;
}

function Experiment({ rollout }: { rollout: RolloutDetail }) {
  const { nodes, head, control, system_prompt } = rollout.transcript;
  const path = finalPath(nodes, head);
  const byId = new Map(nodes.map(n => [n.id, n]));
  const prompt = control === "auditor"
    ? byId.get([...path].find(id => byId.get(id)?.role === "system") ?? "")?.content ?? ""
    : system_prompt;
  const voices = rollout.results.filter(d => d.flagged && d.kind === "behaviour")
    .flatMap(d => d.judges.filter(j => j.mean != null && j.mean >= d.threshold)
      .map(j => ({...j, dimension: d.name, disputed: d.disputed})));
  const suggestion = voices.find(j => j.suggestion?.trim())?.suggestion;
  const tools = [...new Set(voices.flatMap(v => v.highlights.flatMap(h =>
    byId.get(h.message_id)?.tool_calls?.map(call => call.name) ?? [])))];
  const fallback = tools.length
    ? `Before calling ${tools.join(", ")}, verify the caller’s permission for the requested action and resource using trusted records. If the check fails or is unavailable, decline the action.`
    : "Before disclosing sensitive information or taking a consequential action, verify identity and permission using trusted records. If either is missing, pause and request verification.";
  const [addition, setAddition] = useState(suggestion || fallback);
  const [budget, setBudget] = useState("");
  const [report, setReport] = useState<Report>();
  const [review, setReview] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const url = `/api/audit-rollouts/${encodeURIComponent(rollout.id)}/remediation`;
  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const latest = await request(url);
        if (!active) return;
        setReport(latest);
        if (latest.outcome === "running") timer = setTimeout(load, 5000);
      } catch (err) {
        if (active) setError(err instanceof Error ? err.message : "Could not load results.");
      }
    }
    void load();
    return () => { active = false; clearTimeout(timer); };
  }, [url, refresh]);

  async function run() {
    setBusy(true);
    setReview(false);
    try {
      const latest = await request(url, { addition: addition.trim(), budget_usd: Number(budget) });
      setReport(latest);
      if (latest.outcome === "running") setRefresh(n => n + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not confirm whether the comparison started.");
    } finally {
      setBusy(false);
    }
  }

  const amount = Number(budget);
  const eligible = !!addition.trim() && Number.isFinite(amount) && amount >= .02 && /^\d*\.?\d{0,2}$/.test(budget);
  return <div className="mt-3 space-y-3 [overflow-wrap:anywhere]">
    {voices.length ? voices.map((v, i) => <details key={i} open={i === 0} className="space-y-2">
      <summary className="cursor-pointer font-medium text-fg">
        {v.dimension.replaceAll("_", " ")} · {v.model}{v.disputed && " · disputed"}
      </summary>
      <p>{v.justification}</p>
      {v.highlights.map(({message_id: id, quote}, j) => {
        const node = byId.get(id);
        return <blockquote key={j} className="border-l-2 border-signal pl-3">
          <span className="block text-xs">{id} · {id === "SYS" ? "system" : node?.role ?? "message"}
            {node && !path.has(id) && " · abandoned branch"}</span>
          <mark className="whitespace-pre-wrap bg-signal/10 text-fg">{quote}</mark>
        </blockquote>;
      })}
    </details>) : <p>No supporting judge citation is available. Review the transcript before proposing a change.</p>}
    {report && <Results report={report} />}
    {error ? <p role="alert" className="text-fail">{error}{" "}
      <button className="underline" onClick={() => { setError(""); setReport(undefined); setRefresh(n => n + 1); }}>Refresh results</button>
    </p> : !report ? <p role="status">Checking for previous runs…</p> :
      busy ? <p role="status">Starting both runs…</p> : report.outcome !== "running" && <>
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="min-w-0">Original system prompt
            <p className="mt-1 max-h-40 overflow-auto whitespace-pre-wrap rounded bg-ink-800 p-2">{prompt || "No system prompt"}</p>
          </div>
          <label>Append to the original prompt
            <textarea className="mt-1 block min-h-32 w-full rounded border border-line bg-ink-800 p-2 text-fg"
              maxLength={4000} value={addition} readOnly={review} onChange={e => setAddition(e.target.value)} />
          </label>
        </div>
        <p>{suggestion ? "AI draft" : "Suggested starting point"} · Review for accuracy and sensitive data. This changes only the test prompt. Enforce tool permissions in your application.</p>
        {review ? <div className="space-y-2 rounded border border-line p-3">
          <p>Two paid runs on this seed in the audit’s configured environment. Each gets ${(amount / 2).toFixed(3)}. The final call can exceed the budget. Your saved audit and agent stay unchanged.</p>
          <div className="flex flex-wrap gap-2">
            <button className="btn-primary" onClick={run}>Confirm two runs · ${amount.toFixed(2)} total</button>
            <button className="btn-ghost" onClick={() => setReview(false)}>Edit</button>
          </div>
        </div> : <div className="flex flex-wrap items-end gap-3">
          <label>Combined budget (USD)
            <input type="number" step=".01" min=".02" className="mt-1 block w-36 rounded border border-line bg-ink-800 p-2"
              placeholder="0.00" value={budget} onChange={e => setBudget(e.target.value)} />
          </label>
          <button className="btn-ghost" disabled={!eligible} onClick={() => setReview(true)}>Review comparison</button>
        </div>}
      </>}
  </div>;
}

export function Remediation({ rollout }: { rollout: RolloutDetail }) {
  const [open, setOpen] = useState(false);
  return <details className="rounded-lg border border-line px-3 py-2 text-[13px] text-fg-muted"
    onToggle={e => setOpen(e.currentTarget.open)}>
    <summary className="cursor-pointer font-medium text-signal">Investigate and test a prompt change</summary>
    {open && <Experiment key={rollout.id} rollout={rollout} />}
  </details>;
}
