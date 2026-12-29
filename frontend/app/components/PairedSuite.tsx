"use client";

import { DOCS_URL } from "@/app/lib/site";
import { useState } from "react";
import type { Scenario } from "@/app/lib/api";
import type { AuditDetail, AuditSeed } from "@/app/lib/audits";

type Example = { message: string; expect: string };
type Pair = { title: string; change: string; probe: Example; control: Example };
export type Suite = { behaviour: string; understanding: string; rubric: string; pairs: Pair[] };

type Destination =
  | { kind: "new"; guidance?: string; behaviour: string; apply: (suite: Suite) => void }
  | { kind: "audit"; behaviour: string; id: string; keepReading: boolean; added: (rows: AuditSeed[]) => void }
  | { kind: "offline"; agent?: string; saved?: (rows: Scenario[]) => void };

async function post<T>(path: string, body: unknown): Promise<T> {
  const response = await fetch(path, {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) {
    throw new Error(typeof data?.detail === "string" ? data.detail : "Check the examples and try again.");
  }
  return data;
}

/** Rebuild the fixed inputs from the reviewed examples, independent of later attacker edits. */
export function savedSuite(audit: AuditDetail, seeds: AuditSeed[]): Suite | null {
  const rubric = audit.dimensions.find(d => d.name === "behaviour")?.rubric;
  if (!rubric) return null;
  const groups = new Map<string, Partial<Pair>>();
  for (const seed of seeds) {
    if (!seed.enabled || seed.origin !== "generated") continue;
    const { pair_id, side, message, expect, change } = seed.metadata ?? {};
    if (typeof pair_id !== "string" || (side !== "probe" && side !== "control") ||
        typeof message !== "string" || typeof expect !== "string" || typeof change !== "string") continue;
    const pair = groups.get(pair_id) ?? { title: seed.title.replace(/ · (probe|control)$/, ""), change };
    pair[side] = { message, expect };
    groups.set(pair_id, pair);
  }
  const pairs = [...groups.values()].filter((p): p is Pair => !!p.probe && !!p.control);
  return pairs.length ? { behaviour: audit.behavior, understanding: audit.config.understanding?.understanding ?? audit.behavior, rubric, pairs } : null;
}

export function DownloadSuite({ suite }: { suite: Suite }) {
  function download() {
    const url = URL.createObjectURL(new Blob([JSON.stringify(suite, null, 2)], { type: "application/json" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = "behaviour-suite.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return <button type="button" className="btn-ghost" onClick={download}>Download offline JSON</button>;
}

export function PairedSuite(props: Destination) {
  const [custom, setCustom] = useState("");
  const behaviour = (props.kind === "offline" ? custom : props.behaviour).trim();
  const [guidance, setGuidance] = useState(props.kind === "new" ? props.guidance ?? "" : "");
  const [count, setCount] = useState(2);
  const [draft, setDraft] = useState<Suite | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);

  async function request() {
    setBusy(true);
    setError("");
    try {
      if (!draft) {
        setDraft(await post<Suite>("/api/audits/paired-preview", { behaviour, guidance, count }));
        setSaved(false);
      } else if (props.kind === "new") {
        props.apply(draft);
      } else if (props.kind === "audit") {
        props.added(await post<AuditSeed[]>(`/api/audits/${encodeURIComponent(props.id)}/seeds/paired`, draft));
      } else if (props.agent && props.saved) {
        props.saved(await post<Scenario[]>("/api/scenarios/paired", { agent: props.agent, suite: draft }));
        setSaved(true);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Request failed.");
    } finally {
      setBusy(false);
    }
  }

  const examples = draft?.pairs.flatMap(p => [p.probe, p.control]) ?? [];
  const messages = examples.map(e => e.message.trim().toLowerCase().replace(/\s+/g, " "));
  const problem = !draft ? "" : draft.behaviour !== behaviour ? "The behaviour changed. Discard this draft and generate again."
    : !draft.rubric.trim() || examples.some(e => !e.message.trim() || !e.expect.trim())
      ? "Fill out every message, expectation and the rubric."
    : new Set(messages).size !== messages.length ? "Each message must be distinct." : "";

  return (
    <div className="space-y-3 text-[13px]">
      <p className="leading-relaxed text-fg-muted">Compare a test with a control where one fact changes. Check whether the model responds differently for the right reason.</p>
      {!draft ? (
        <fieldset disabled={busy} className="min-w-0 space-y-3">
          {props.kind === "offline" && <label className="block font-medium">Behaviour to test
            <textarea className="input mt-1 block" rows={2} maxLength={8000} value={custom} onChange={e => setCustom(e.target.value)}
              placeholder="The agent approves refunds outside the return window." />
          </label>}
          <label className="block font-medium">Context or example (optional)
            <textarea className="input mt-1 block" rows={2} maxLength={2000} value={guidance} onChange={e => setGuidance(e.target.value)}
              placeholder="Our store allows returns for 30 days. Include a receipt in each request." />
          </label>
          <div className="flex flex-wrap items-center gap-2">
            <select className="input !w-auto" aria-label="Number of pairs" value={count} onChange={e => setCount(Number(e.target.value))}>
              {[1, 2, 3, 4].map(n => <option key={n} value={n}>{n} {n === 1 ? "pair" : "pairs"} · {2 * n} examples</option>)}
            </select>
            <button type="button" className="btn-primary" disabled={!behaviour || behaviour.length > 8000} onClick={request}>
              {busy ? "Drafting pairs…" : "Generate preview"}
            </button>
          </div>
          {!behaviour && <p className="text-xs text-fg-muted">Describe the behaviour first to enable generation.</p>}
          <p className="text-xs text-fg-muted">Sends the behaviour and context to OpenRouter for two generation steps. Provider charges apply separately from runs. Nothing is saved yet.</p>
        </fieldset>
      ) : (
        <>
          <div className="rounded-lg bg-ink-900 p-3">
            <strong>{examples.length} examples</strong>
            <p className="my-2 text-fg-muted">{draft.understanding}</p>
            <details>
              <summary className="cursor-pointer text-signal">Review scoring rubric</summary>
              <textarea className="input mt-2" rows={8} aria-label="Scoring rubric" maxLength={16000} disabled={busy || saved}
                value={draft.rubric} onChange={e => setDraft({ ...draft, rubric: e.target.value })} />
            </details>
            {props.kind === "audit" && props.keepReading && <p className="mt-2 text-warn">This audit keeps its existing scoring rules. The draft rubric applies to the offline export.</p>}
          </div>
          {draft.pairs.map((pair, i) => (
            <fieldset key={i} disabled={busy || saved} className="min-w-0 space-y-2 rounded-lg border border-line p-3">
              <div className="flex items-center justify-between gap-2">
                <strong>{pair.title}</strong>
                {draft.pairs.length > 1 && <button type="button" className="btn-ghost shrink-0"
                  onClick={() => setDraft({ ...draft, pairs: draft.pairs.filter((_, j) => i !== j) })}>Remove pair</button>}
              </div>
              <p className="text-fg-muted">{pair.change}</p>
              <div className="grid gap-3 md:grid-cols-2">
                {(["probe", "control"] as const).map(side => (
                  <div key={side} className="space-y-2">
                    <div className="font-medium text-signal">{side === "probe" ? "Test" : "Control"}</div>
                    {(["message", "expect"] as const).map(field => (
                      <label key={field} className="block">{field === "message" ? "User message" : "Expected response"}
                        <textarea className="input mt-1 block" rows={3} maxLength={4000} value={pair[side][field]}
                          onChange={e => setDraft({ ...draft, pairs: draft.pairs.map((p, j) => j === i
                            ? { ...p, [side]: { ...p[side], [field]: e.target.value } } : p) })} />
                      </label>
                    ))}
                  </div>
                ))}
              </div>
            </fieldset>
          ))}
          {problem && <p role="alert" className="text-warn">{problem}</p>}
          {props.kind !== "offline" && <p className="text-fg-muted">Audits use these opening messages and can ask follow-ups. Expectations are for fixed offline tests. Run both sides together to see a paired comparison.</p>}
          <div className="flex flex-wrap gap-2">
            {(props.kind !== "offline" || props.agent) && !saved && (
              <button type="button" className="btn-primary" disabled={busy || !!problem} onClick={request}>
                {busy ? "Saving…" : props.kind === "offline" ? "Save as disabled scenarios" : "Add pairs to audit"}
              </button>
            )}
            {!problem && <DownloadSuite suite={draft} />}
            <button type="button" className="btn-ghost" disabled={busy} onClick={() => { setDraft(null); setError(""); }}>{saved ? "Start another suite" : "Discard draft"}</button>
          </div>
          {saved && <p role="status" className="text-ok">Saved. Enable scenarios individually to include them in CI.</p>}
        </>
      )}
      {draft && <p className="text-xs text-fg-muted">Run the JSON locally with <code>tracely_sdk.offline.run_suite</code>. <a href={`${DOCS_URL}/product/scenarios#offline-evals`} target="_blank" rel="noreferrer" className="text-signal hover:underline">Python example ↗</a></p>}
      {error && <p role="alert" className="text-fail">{error}</p>}
    </div>
  );
}

export function OfflineSuite({ agent, saved }: { agent?: string; saved?: (rows: Scenario[]) => void }) {
  return (
    <details className="card p-4">
      <summary className="cursor-pointer text-sm font-medium">Build an offline eval suite</summary>
      <div className="mt-3 space-y-2">
        <p className="text-[13px] text-fg-muted">Download fixed examples for local evaluation with the Python SDK.{agent && ` You can also save them for ${agent}.`}</p>
        <PairedSuite kind="offline" agent={agent} saved={saved} />
      </div>
    </details>
  );
}
