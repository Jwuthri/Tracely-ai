"use client";

import { useState } from "react";
import { updateEvaluator, type EvaluatorDef } from "../lib/evaluators";
import { EvaluatorPlayground } from "./EvaluatorPlayground";

type Version = Omit<EvaluatorDef, "id" | "kind" | "score_name" | "created_at"> & {
  revision: number;
  saved_at: string | null;
  restored_from: number | null;
};

function settings(v: Version): Record<string, unknown> {
  return {
    ...v.config, name: v.name, description: v.description, level: v.level, enabled: v.enabled,
    target_agent: v.target_agent, target_env: v.target_env, sampling: v.sampling,
  };
}

function formatted(value: unknown) {
  if (value === undefined) return "Default";
  if (typeof value === "string") return value || "Empty";
  return JSON.stringify(value, null, 2);
}

function Diff({ left, right }: { left: Version; right: Version }) {
  const a = settings(left), b = settings(right);
  const changes = Object.keys({ ...a, ...b }).filter(k => JSON.stringify(a[k]) !== JSON.stringify(b[k]));
  if (!changes.length) return <p className="text-fg-muted">These versions have identical settings.</p>;
  return <div className="max-h-64 space-y-2 overflow-auto">
    {changes.map(k => <div key={k}>
      <h5 className="mb-1 font-medium capitalize">{k.replaceAll("_", " ")}</h5>
      <div className="grid grid-cols-2 gap-2">
        {[a[k], b[k]].map((value, i) => <pre key={i}
          className="whitespace-pre-wrap rounded bg-ink-800 p-2 font-sans [overflow-wrap:anywhere]">
          {formatted(value)}
        </pre>)}
      </div>
    </div>)}
  </div>;
}

export function EvaluatorVersions({ evaluator, onRestored }: {
  evaluator: EvaluatorDef; onRestored: (saved: EvaluatorDef) => void;
}) {
  const [versions, setVersions] = useState<Version[]>([]);
  const [from, setFrom] = useState<number>();
  const [to, setTo] = useState(evaluator.revision);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const left = versions.find(v => v.revision === from);
  const right = versions.find(v => v.revision === to);
  const oldest = versions.at(-1)?.revision;

  async function load(before?: number) {
    setBusy(true);
    setError("");
    try {
      const path = "/api/evaluators/" + encodeURIComponent(evaluator.id) + "/versions";
      const res = await fetch(path + (before ? "?before=" + before : ""), { cache: "no-store" });
      if (!res.ok) throw new Error("Couldn’t load version history. Try again.");
      const data: { current: number; versions: Version[] } = await res.json();
      if (data.current !== evaluator.revision) throw new Error("This evaluator changed. Reload to see the latest version.");
      setVersions(current => before ? [...current, ...data.versions] : data.versions);
      if (!before) setFrom(data.versions[1]?.revision);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn’t load versions.");
    } finally {
      setBusy(false);
    }
  }

  async function restore() {
    if (!left || busy) return;
    setBusy(true);
    setError("");
    try {
      const saved = await updateEvaluator(evaluator.id, {
        expected_revision: evaluator.revision, restore_revision: left.revision,
      });
      onRestored(saved);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn’t restore this version.");
      setConfirm(false);
    } finally {
      setBusy(false);
    }
  }

  return <details className="rounded-lg border border-line px-3 py-2.5 text-xs leading-relaxed"
    onToggle={e => { if (e.currentTarget.open && !versions.length && !busy) void load(); }}>
    <summary className="cursor-pointer font-medium text-signal">Version history · v{evaluator.revision}</summary>
    <div className="space-y-3 pt-3">
      {busy && <p role="status">Working…</p>}
      {error && <p role="alert" className="text-fail">{error}</p>}
      {versions.length === 1 && <p className="text-fg-muted">Save a change to compare versions or restore these settings.</p>}
      {left && right && <>
        <div className="grid grid-cols-2 gap-2">
          {[left, right].map((v, i) => <label key={i} className="min-w-0">
            <span className="text-fg-muted">{i === 0 ? "From" : "Compare with"}</span>
            <select className="mt-1 block w-full rounded-md border border-line bg-ink-800 p-1.5"
              disabled={busy} value={v.revision} onChange={e => {
                (i === 0 ? setFrom : setTo)(Number(e.target.value));
                setConfirm(false);
              }}>
              {versions.map(item => <option key={item.revision} value={item.revision}>
                v{item.revision}{item.revision === evaluator.revision && " · Current"}
                {item.saved_at && " · " + new Date(item.saved_at).toLocaleString()}
                {item.restored_from && " · Restored from v" + item.restored_from}
              </option>)}
            </select>
          </label>)}
        </div>
        {oldest && oldest > 1 && <button type="button" disabled={busy} onClick={() => load(oldest)}
          className="text-signal hover:underline">Load older versions</button>}
        {from === to ? <p>Choose two different versions.</p> : <>
          <Diff left={left} right={right} />
          {left.level !== right.level || [left, right].some(v => v.config.execution_mode === "sequential")
            ? <p className="text-fg-muted">To test both versions, choose batch checks at the same level.</p>
            : evaluator.kind !== "code" && <EvaluatorPlayground key={left.revision + "-" + right.revision}
              evaluatorId={evaluator.id} kind={evaluator.kind} level={left.level}
              versions={[left.revision, right.revision]} draft={() => ({})} />}
        </>}
        {left.revision !== evaluator.revision && <div className="space-y-2 border-t border-line pt-3">
          {confirm && <p className="text-warn">
            Restoring v{left.revision} creates a new version and discards unsaved edits.
            {left.level !== evaluator.level && " Changing the evaluation level deletes existing scores."}
          </p>}
          <button type="button" className="rounded-md border border-line px-3 py-1 text-signal" disabled={busy}
            onClick={() => confirm ? restore() : setConfirm(true)}>
            {confirm ? "Confirm restore" : "Restore v" + left.revision}
          </button>
          {confirm && <button type="button" className="ml-3" disabled={busy} onClick={() => setConfirm(false)}>Keep current</button>}
        </div>}
      </>}
    </div>
  </details>;
}
