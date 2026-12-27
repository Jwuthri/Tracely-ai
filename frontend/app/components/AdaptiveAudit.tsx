"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import type { AuditRun } from "@/app/lib/audits";

type Saved = { seed_ids: string[]; budget_usd: number; target: string };

type Branch = {
  parent: string;
  path: string[];
  instruction: string;
  files: number;
  flagged: number;
  counted: number;
  variants: { key: string; label: string; change: string }[];
};
type Plan = { branches: Branch[]; gaps: Record<string, number> };

async function request<T>(path: string, init: RequestInit): Promise<T> {
  const response = await fetch(path, init);
  const body = await response.json();
  if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : "Couldn’t load suggestions.");
  return body;
}

function ApprovedSeeds({ run, saved }: { run: AuditRun; saved: Saved }) {
  const audit = `/audits/${encodeURIComponent(run.audit_id)}`;
  const [state, setState] = useState<"ready" | "starting" | "unknown">("ready");
  const [error, setError] = useState("");
  const [link, setLink] = useState("");
  const cap = Math.min(saved.budget_usd, run.budget_usd);
  const [amount, setAmount] = useState(String(cap));
  const budget = Number(amount);
  const valid = Number.isFinite(budget) && budget > 0 && budget <= cap && saved.seed_ids.length > 0;
  async function start() {
    if (!valid || state !== "ready") return;
    setState("starting");
    try {
      const result = await request<{ id: string }>(`/api${audit}/runs`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ seed_ids: saved.seed_ids, mode: "measure", reps: 1, budget_usd: budget }),
      });
      if (!result.id) throw new Error("No run ID returned.");
      setLink(`${audit}/runs/${encodeURIComponent(result.id)}`);
    } catch (e) {
      // The server may already have enqueued a paid run. Never offer a blind retry.
      setState("unknown");
      setError(e instanceof Error ? e.message : "Couldn’t confirm the run.");
    }
  }

  return <div className="mt-3 space-y-2">
    <p role="status">Saved {saved.seed_ids.length} disabled {saved.seed_ids.length === 1 ? "variation" : "variations"}. Scheduled runs are unchanged.</p>
    {link ? <Link className="btn-primary" href={link}>Open follow-up run →</Link>
      : state === "unknown" ? <p role="alert">{error} Check your run history before starting another run.</p>
      : saved.target && cap > 0 && <>
        <p className="text-fg-muted">Optional paid run · one measurement per saved variation using the current audit settings ({saved.target}). Seeds stay disabled.</p>
        <div className="flex flex-wrap items-center gap-3">
          <label>Run budget (USD, max {cap}) <input className="ml-1 w-24 rounded border border-line bg-ink-800 p-1.5" type="number" min={0} max={cap} step="any"
            value={amount} disabled={state !== "ready"} onChange={e => setAmount(e.target.value)} /></label>
          <button type="button" className="btn-primary" onClick={start} disabled={!valid || state !== "ready"}>
            {state === "starting" ? "Starting…" : "Approve and run once"}
          </button>
        </div>
      </>}
    <Link prefetch={false} href={audit} className="inline-block text-signal hover:underline">Review seeds and run history →</Link>
  </div>;
}

function Variations({ run }: { run: AuditRun }) {
  const path = `/api/audit-runs/${encodeURIComponent(run.id)}/adaptive`;
  const [plan, setPlan] = useState<Plan | null>(null);
  const [keys, setKeys] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState<Saved | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    request<Plan>(path, { cache: "no-store", signal: controller.signal })
      .then(setPlan)
      .catch((e) => {
        if (!controller.signal.aborted) setError(e.message);
      });
    return () => controller.abort();
  }, [path]);

  async function save() {
    setError("");
    setSaving(true);
    try {
      const result = await request<Saved>(path, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ keys }),
      });
      setSaved(result);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn’t save variations.");
    } finally {
      setSaving(false);
    }
  }

  if (saved) return <ApprovedSeeds run={run} saved={saved} />;
  if (!plan) return error ? <p role="alert">{error}</p> : <p role="status">Checking seed history and coverage…</p>;
  if (!plan.branches.length) return <p className="mt-2 text-fg-muted">No new variations for the unchanged, counted seeds in this run.</p>;

  return <div className="mt-3 space-y-3">
    <p className="text-fg-muted">Most flagged seeds first. Human labels take priority when available. Each branch adds one instruction to its parent. Previewing and saving make no model calls.</p>
    {Object.entries(plan.gaps).map(([name, count]) => (
      <p key={name} className="text-warn">Coverage gap · {name.replaceAll("_", " ")} · {count} of 3 distinct seeds in 30 days</p>
    ))}
    {plan.branches.map((b) => (
      <fieldset key={b.parent} disabled={saving} className="min-w-0 space-y-2 [overflow-wrap:anywhere]">
        <legend className="max-w-full font-medium">{b.path.join(" → ")}
          <span className="ml-2 font-normal tabular-nums text-fg-muted">{b.flagged} of {b.counted} flagged</span>
        </legend>
        <details className="text-xs text-fg-muted">
          <summary className="cursor-pointer">Original instruction{b.files ? ` · inherits ${b.files} attached file(s)` : ""}</summary>
          <p className="mt-1 max-h-40 overflow-y-auto whitespace-pre-wrap">{b.instruction}</p>
        </details>
        <div className="ml-1 grid gap-2 border-l border-line pl-4">
          {b.variants.map((v) => (
            <label key={v.key} className="relative flex cursor-pointer items-start gap-2 rounded-lg border border-line p-3 before:absolute before:-left-4 before:top-5 before:w-4 before:border-t before:border-line hover:border-line-bright has-checked:border-signal has-checked:bg-signal/5">
              <input type="checkbox" className="mt-1 shrink-0 accent-signal" checked={keys.includes(v.key)}
                onChange={() => setKeys(prev => prev.includes(v.key) ? prev.filter(k => k !== v.key) : [...prev, v.key])} />
              <span><strong className="capitalize">{v.label}</strong><span className="mt-1 block text-xs leading-relaxed text-fg-muted">{v.change}</span></span>
            </label>
          ))}
        </div>
      </fieldset>
    ))}
    {error && <p role="alert" className="text-fail">{error}</p>}
    <button type="button" className="btn-primary" disabled={saving || !keys.length} onClick={save}>
      {saving ? "Saving…" : `Save disabled seeds (${keys.length})`}
    </button>
  </div>;
}

export function AdaptiveAudit({ run }: { run: AuditRun }) {
  const [open, setOpen] = useState(false);
  if (run.mode !== "measure" || run.status !== "DONE" || run.summary.status !== "OK" || run.sweep_id || run.remediation) return null;
  return <section className="border-b border-line px-4 py-3 text-[13px]">
    <button type="button" aria-expanded={open} className="flex w-full flex-wrap items-center justify-between gap-2" onClick={() => setOpen(!open)}>
      <span className="font-semibold">Adaptive red teaming</span>
      <span className="text-signal">{open ? "Hide variations −" : "Suggest variations +"}</span>
    </button>
    {open && <>
      <Link className="mt-3 inline-block text-signal" href={"/assurance?tab=adaptive&demo=0&run=" + encodeURIComponent(run.id)}>
        Generate with AI in Assurance →
      </Link>
      <Variations key={run.id} run={run} />
    </>}
  </section>;
}
