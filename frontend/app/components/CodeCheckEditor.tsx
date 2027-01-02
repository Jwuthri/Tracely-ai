"use client";

import { useEffect, useState, type KeyboardEvent } from "react";
import { testCodeEvaluator, type CodeTestRow, type EvaluatorConfig, type EvaluatorLevel } from "../lib/evaluators";

// A Python check: the code, the optional threshold, and a test run on recent traces.

type Group = "CONVERSATION" | "AGENT_RUN" | "SPAN";

export const CODE_STARTERS: Record<Group, string> = {
  AGENT_RUN: `def evaluate(item):
    # item["input"], item["output"] and item["spans"] are this turn
    if not item["output"].strip():
        return {"pass": False, "reason": "The agent gave no answer"}
    return True
`,
  SPAN: `def evaluate(item):
    # item is one step: type, name, input, output, is_error, duration_ms…
    if item["is_error"]:
        return {"pass": False, "reason": item["error"] or "The step failed"}
    return True
`,
  CONVERSATION: `def evaluate(item):
    # item["turns"] is every turn, oldest first
    answers = [turn["output"] for turn in item["turns"]]
    if len(set(answers)) < len(answers):
        return {"pass": False, "reason": "The agent repeated itself"}
    return True
`,
};

const FIELDS: Record<Group, string> = {
  AGENT_RUN: `trace_id, thread_id, env
input          what the user said, as text
output         what the agent answered, as text
duration_ms
spans          every step of the turn, each with the fields below
  id, parent_id, type, name, model
  input, output  parsed when they are JSON
  is_error, error, duration_ms, tokens, cost, metadata`,
  SPAN: `id, parent_id, trace_id, thread_id
type           TOOL, GENERATION, CHAIN, THINKING…
name, model
input, output  parsed when they are JSON
is_error, error, duration_ms, tokens, cost, metadata`,
  CONVERSATION: `thread_id
turns          oldest first, each with
  trace_id, env, input, output, duration_ms
  spans          every step: id, type, name, input, output, is_error…`,
};

export function CodeCheckEditor({ code, threshold, level, unavailable, onCode, onThreshold, draft }: {
  code: string;
  threshold: string;
  level: EvaluatorLevel;
  unavailable: string; // why checks can't run here; "" when they can
  onCode: (code: string) => void;
  onThreshold: (threshold: string) => void;
  draft: () => EvaluatorConfig; // throws with the problem when the form can't be tested
}) {
  const group: Group = level === "CONVERSATION" || level === "AGENT_RUN" ? level : "SPAN";

  // Tab indents, as everywhere Python is written. Shift+Tab still leaves the field.
  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key !== "Tab" || e.shiftKey || e.metaKey || e.ctrlKey || e.altKey) return;
    e.preventDefault();
    const el = e.currentTarget;
    const at = el.selectionStart + 4;
    onCode(code.slice(0, el.selectionStart) + "    " + code.slice(el.selectionEnd));
    requestAnimationFrame(() => el.setSelectionRange(at, at));
  }

  return (
    <div data-column-guide="code" className="space-y-3">
      {unavailable && (
        <p role="alert" className="rounded-lg border border-warn/30 bg-warn/10 px-3 py-2 text-[12px] text-warn">
          {unavailable} You can save this check switched off.
        </p>
      )}
      <div>
        <label htmlFor="check-code" className="mb-1.5 block text-[10.5px] font-medium uppercase tracking-wider text-fg-faint">
          Python
        </label>
        <textarea
          id="check-code"
          value={code}
          onChange={(e) => onCode(e.target.value)}
          onKeyDown={onKeyDown}
          rows={14}
          spellCheck={false}
          autoCapitalize="off"
          autoCorrect="off"
          wrap="off"
          className="w-full resize-y overflow-x-auto rounded-lg border border-line bg-ink-900/60 px-3 py-2 font-mono text-[12px] leading-relaxed text-fg focus:border-signal/40 focus:outline-none"
        />
        <p className="mt-1.5 text-[11px] leading-relaxed text-fg-muted">
          Return <code>True</code> or <code>False</code>, a number, or{" "}
          <code>{'{"pass": …, "score": …, "reason": …}'}</code>. Standard library only, no network, 5 seconds per item.
        </p>
      </div>
      <details className="text-[11.5px]">
        <summary className="cursor-pointer text-signal">What the function receives</summary>
        <pre className="mt-2 overflow-x-auto rounded-lg border border-line bg-ink-900/60 px-3 py-2 font-mono text-[11px] leading-relaxed text-fg-muted">
          {FIELDS[group]}
        </pre>
      </details>
      <div>
        <label htmlFor="check-threshold" className="mb-1.5 block text-[10.5px] font-medium uppercase tracking-wider text-fg-faint">
          Pass threshold <span className="font-normal normal-case tracking-normal">(a returned number passes at or above this)</span>
        </label>
        <input
          id="check-threshold"
          value={threshold}
          onChange={(e) => onThreshold(e.target.value)}
          inputMode="decimal"
          placeholder="none"
          className="w-32 rounded-lg border border-line bg-ink-900/60 px-3 py-2 font-mono text-[12px] text-fg placeholder:text-fg-faint/60 focus:border-signal/40 focus:outline-none"
        />
      </div>
      {!unavailable && <CodeTest key={level + code + threshold} level={level} draft={draft} />}
    </div>
  );
}

const TONE: Record<string, string> = { PASS: "text-ok", FAIL: "text-fail", ERROR: "text-warn" };

// Keyed on the draft by its parent, so results never outlive the code they came from.
function CodeTest({ level, draft }: { level: EvaluatorLevel; draft: () => EvaluatorConfig }) {
  const [busy, setBusy] = useState(false);
  const [rows, setRows] = useState<CodeTestRow[] | null>(null);
  const [error, setError] = useState("");

  async function run() {
    setBusy(true);
    setError("");
    setRows(null);
    try {
      setRows(await testCodeEvaluator(level, draft()));
    } catch (e) {
      setError(e instanceof Error ? e.message : "The test failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-2 rounded-lg border border-line px-3 py-2.5 text-[12px]">
      <div className="flex flex-wrap items-center gap-3">
        <button type="button" onClick={() => void run()} disabled={busy}
          className="rounded-md border border-line px-3 py-1 text-signal hover:bg-ink-700 disabled:opacity-50">
          {busy ? "Running…" : "Test on recent traces"}
        </button>
        <span className="text-fg-muted">Nothing is saved.</span>
      </div>
      {error && <p role="alert" className="text-fail">{error}</p>}
      {rows?.length === 0 && <p role="status" className="text-fg-muted">No recent item matches this level. Send a trace, or pick another level.</p>}
      {rows && rows.length > 0 && (
        <ul aria-label="Test results" className="divide-y divide-line">
          {rows.map((r, i) => (
            <li key={i} className="space-y-1 py-2">
              <div className="flex items-baseline gap-2">
                <b className={TONE[r.verdict] ?? "text-fg"}>{r.verdict === "INFO" ? "No verdict" : r.verdict}</b>
                {r.value !== null && <span className="tabular-nums">{Number(r.value.toFixed(3))}</span>}
                <a className="min-w-0 flex-1 truncate text-fg-muted hover:text-signal hover:underline" target="_blank" rel="noopener noreferrer"
                  href={r.trace_id ? `/traces/${encodeURIComponent(r.trace_id)}` : `/sessions/${encodeURIComponent(r.thread_id)}`}>
                  {r.label || r.trace_id || r.thread_id}
                </a>
                {r.ms !== null && <span className="shrink-0 tabular-nums text-fg-muted">{r.ms < 1000 ? `${Math.round(r.ms)} ms` : `${(r.ms / 1000).toFixed(1)} s`}</span>}
              </div>
              {r.comment && <p className="text-fg-muted [overflow-wrap:anywhere]">{r.comment}</p>}
              <details>
                <summary className="cursor-pointer text-fg-faint">Data it received</summary>
                <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap rounded bg-ink-800 p-2 font-mono text-[10.5px] [overflow-wrap:anywhere]">{r.item}</pre>
              </details>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Why Python checks can't run on this deployment, or "" when they can (or nobody knows yet: the
 *  API refuses an enabled one anyway). */
export function useCodeUnavailable(open: boolean): string {
  const [detail, setDetail] = useState("");
  useEffect(() => {
    if (!open) return;
    void fetch("/api/evaluators/code", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((d: { available?: boolean; detail?: string } | null) => setDetail(d?.available === false ? d.detail || "Code evaluators can’t run on this deployment." : ""))
      .catch(() => {});
  }, [open]);
  return detail;
}
