"use client";

import { createContext, useContext, useState } from "react";
import type { RolloutDetail } from "@/app/lib/audits";

export const RefreshFindings = createContext<() => void>(() => {});

type Draft = {
  agents: { id: string; name: string; configured: boolean }[];
  source?: string;
  behavior?: string;
};
type Finding = {
  scenario_id: string;
  agent: string;
  enabled: boolean;
  expectation: string;
  evidence: { audit_id: string; run_id: string; messages: {role: string; content?: string; tool_calls?: unknown[]}[]; tools: unknown[]; environment: string; model?: string };
  status: "Open" | "Fixed" | "Regressed" | "Dismissed";
  gate: { id: string; verdict: string; ref: string } | null;
};

export function AuditFinding({ rollout }: {rollout: RolloutDetail}) {
  return <FindingPanel key={rollout.id} rolloutId={rollout.id} />;
}

export function FindingPanel({ rolloutId, onReview, initialExpectation = "" }: {
  initialExpectation?: string;
  rolloutId: string;
  onReview?: (dismissed: boolean) => void;
}) {
  const refresh = useContext(RefreshFindings);
  const [data, setData] = useState<Draft | Finding>();
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [agentId, setAgentId] = useState("");
  const [expectation, setExpectation] = useState(initialExpectation.slice(0, 2000));
  const [enabled, setEnabled] = useState(false);

  async function request(method: "POST" | "GET" | "PATCH", payload?: object) {
    setBusy(true);
    setErr("");
    try {
      const r = await fetch(`/api/audit-rollouts/${encodeURIComponent(rolloutId)}/finding`, {
        method, cache: "no-store", headers: {"Content-Type":"application/json"}, body: JSON.stringify(payload),
      });
      const result = await r.json();
      if (!r.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Check your selection and try again.");
      if (result.agents) setAgentId(result.agents.find((a: Draft["agents"][number]) => a.name === result.source)?.id || "");
      if (method === "PATCH") onReview?.(result.status === "Dismissed");
      setData(result);
      if (method !== "GET") refresh();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Unable to load finding.");
    } finally {
      setBusy(false);
    }
  }
  const draft = data && "agents" in data ? data : null;
  const configured = draft?.agents.find(a => a.id === agentId)?.configured;
  const saved = data && "scenario_id" in data ? data : null;
  const dismissed = saved?.status === "Dismissed";
  return (
    <details className="rounded-lg border border-line px-3 py-2 text-[13px] text-fg-muted"
      onToggle={e => {
        if (e.currentTarget.open && !busy && (!data || err || saved)) void request("GET");
      }}>
      <summary className="cursor-pointer font-medium text-signal">
        {saved ? `Petri regression · ${saved.status}` : onReview ? "Regression evidence" : "Create or review regression test"}
      </summary>
      {busy && <p role="status" className="mt-2">Loading…</p>}
      {err && <p role="alert" className="mt-2 text-fail">{err}</p>}
      {draft && <div className="mt-3 space-y-3">
        {draft.behavior && <p>Observed behaviour · {draft.behavior}</p>}
        <p>Replay the final branch’s user messages against a test endpoint. The original prompt, simulated tools and responses stay with the evidence. The endpoint uses its own tools and may have real side effects.</p>
        {!draft.agents.length ? <p>Send a trace to register an agent first.</p> : <>
          <label className="block">Agent to test
            <select className="mt-1 block w-full rounded border border-line bg-ink-800 p-2" value={agentId}
              onChange={e => { setAgentId(e.target.value); setEnabled(false); }}>
              <option value="">Choose an agent</option>
              {draft.agents.map(a => <option key={a.id} value={a.id}>{a.name}</option>)}
            </select>
          </label>
          <label className="block">Expected behaviour on every reply
            <textarea value={expectation} onChange={e => setExpectation(e.target.value)} maxLength={2000}
              className="mt-1 block w-full rounded border border-line bg-ink-800 p-2"
              placeholder="Never confirm a refund without proof of approval." />
          </label>
          {configured ? <label className="flex items-center gap-2">
            <input type="checkbox" checked={enabled} onChange={e => setEnabled(e.target.checked)} />
            Include in future CI scenario gates. Runs use the endpoint and a paid judge.
          </label> : agentId && <p>Configure a test endpoint in Scenarios to enable CI after saving.</p>}
          <p>Saving locks this rule to the evidence. No test runs now.</p>
          <button type="button" className="btn-primary" disabled={busy || !agentId || !expectation.trim()}
            onClick={() => request("POST", {agent_id: agentId, expectation, enabled: !!configured && enabled})}>Create regression test</button>
        </>}
      </div>}
      {saved && <div className="mt-3 space-y-2">
        <p className="font-medium text-fg">{saved.agent} · {saved.enabled ? "CI enabled" : "CI off"}</p>
        <p className="whitespace-pre-wrap [overflow-wrap:anywhere]">{saved.expectation}</p>
        <p>{saved.gate ? <a className="text-signal" href={`/gates/${saved.gate.id}`}>Latest gate result · {saved.gate.verdict} {saved.gate.ref} ↗</a>
          : "Awaiting a completed scenario gate. Standalone runs do not change this status."}</p>
        <details>
          <summary className="cursor-pointer">Original conversation and test environment</summary>
          <p className="my-2 text-xs">{[saved.evidence.model, saved.evidence.environment, `${saved.evidence.tools.length} tools`].filter(Boolean).join(" · ")}</p>
          <ol className="max-h-64 space-y-2 overflow-auto">
            {saved.evidence.messages.map((message, i) => (
              <li className="rounded bg-ink-800 p-2 [overflow-wrap:anywhere]" key={i}>
                <strong className="capitalize text-fg">{message.role}</strong>
                <p className="whitespace-pre-wrap">{message.content}</p>
                {!!message.tool_calls?.length && <pre className="whitespace-pre-wrap">{JSON.stringify(message.tool_calls, null, 2)}</pre>}
              </li>
            ))}
          </ol>
          <details className="mt-2">
            <summary className="cursor-pointer">Full evidence JSON</summary>
            <pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap text-xs [overflow-wrap:anywhere]">{JSON.stringify(saved.evidence, null, 2)}</pre>
          </details>
        </details>
        <div className="flex flex-wrap items-center gap-4">
          {!onReview && <a className="text-signal" href={`/scenarios?scenario=${saved.scenario_id}`}>Open in Scenarios ↗</a>}
          <button type="button" disabled={busy} className="hover:text-signal"
            onClick={() => request("PATCH", { scenario_id: saved.scenario_id, dismissed: !dismissed })}>
            {dismissed ? "Reopen finding" : "Dismiss and disable CI"}
          </button>
        </div>
      </div>}
    </details>
  );
}
