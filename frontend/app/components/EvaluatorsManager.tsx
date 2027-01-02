"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { EVALUATOR_RECIPE } from "../lib/alerts";
import { KIND_LABEL, LEVEL_LABEL, deleteColumnError, deleteEvaluator, listEvaluators, updateEvaluator, type EvaluatorDef } from "../lib/evaluators";
import { AddColumnModal } from "./AddColumnModal";
import { Toggle } from "./Toggle";
import { Badge } from "./ui";

/** The /evaluators list: create, edit, arm/disarm, delete — and a one-click alert per column. */
export function EvaluatorsManager() {
  const [rows, setRows] = useState<EvaluatorDef[] | null>(null);
  const [modal, setModal] = useState<{ open: boolean; editing: EvaluatorDef | null }>({ open: false, editing: null });
  const [mode, setMode] = useState<"guide" | "ai">();
  const [created, setCreated] = useState<string>();
  const [err, setErr] = useState<string | null>(null);

  const reload = () => void listEvaluators().then(setRows);
  useEffect(reload, []);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get("new") === "1") {
      const requested = params.get("mode");
      if (requested === "guide" || requested === "ai") setMode(requested);
      setModal({ open: true, editing: null });
    }
  }, []);

  function closeModal() {
    setModal({ open: false, editing: null });
    setMode(undefined);
    const url = new URL(window.location.href);
    if (url.searchParams.get("new") === "1") {
      url.searchParams.delete("new");
      if (mode) url.searchParams.delete("mode");
      window.history.replaceState(null, "", url);
    }
  }

  async function toggle(ev: EvaluatorDef, enabled: boolean) {
    try {
      const d = await updateEvaluator(ev.id, { enabled, expected_revision: ev.revision });
      setRows((prev) => prev?.map((x) => (x.id === d.id ? d : x)) ?? null);
    } catch (e) {
      // The API says why: a Python check needs a sandbox, an edit raced another one.
      const why = e instanceof Error && e.message ? ` ${e.message}` : "";
      setErr(`Could not ${enabled ? "enable" : "disable"} “${ev.name}”.${why}`);
    }
  }

  async function remove(ev: EvaluatorDef) {
    if (!confirm(`Delete evaluator “${ev.name}”? Its column disappears from the traces table.`)) return;
    try {
      await deleteEvaluator(ev.id);
      setRows((prev) => prev?.filter((x) => x.id !== ev.id) ?? null);
    } catch (e) {
      setErr(deleteColumnError(e, ev.name));
    }
  }

  return (
    <section className="reveal card overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-3">
        <span className="text-[13px] font-semibold text-fg">
          Evaluators {rows ? <span className="font-mono text-[11px] text-fg-faint">({rows.length})</span> : null}
        </span>
        <button onClick={() => setModal({ open: true, editing: null })} className="btn-primary text-[12.5px]">
          + New evaluator
        </button>
      </div>

      {created && (
        <p role="status" className="border-b border-line bg-signal/5 px-4 py-3 text-sm text-fg">
          Created “{created}”. <Link href="/traces" className="text-signal hover:underline">View scores in Traces →</Link>
        </p>
      )}

      {err ? (
        <p role="alert" className="border-b border-line px-4 py-2 text-[12.5px] text-fail">
          {err}
        </p>
      ) : null}

      {rows === null ? (
        <div className="px-4 py-12 text-center text-[13px] text-fg-faint">Loading…</div>
      ) : rows.length === 0 ? (
        <div className="px-4 py-12 text-center text-[13px] text-fg-muted">
          No evaluators yet. Start from the template library — most teams begin with a tool-success check and a
          goal-completion judge.
          <div className="mt-4">
            <button onClick={() => setModal({ open: true, editing: null })} className="btn-primary text-[12.5px]">
              Browse templates
            </button>
          </div>
        </div>
      ) : (
        <div className="divide-y divide-line">
          {rows.map((ev) => (
            <div key={ev.id} className="flex flex-wrap items-center gap-x-3 gap-y-2 px-4 py-3.5">
              <div className="min-w-0 basis-full sm:flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    onClick={() => setModal({ open: true, editing: ev })}
                    className="text-[13.5px] font-medium text-fg transition-colors hover:text-signal"
                  >
                    {ev.name}
                  </button>
                  <Badge variant={ev.kind === "llm_judge" ? "signal" : "info"}>
                    {KIND_LABEL[ev.kind] ?? ev.kind}
                  </Badge>
                  <span className="font-mono text-[10.5px] text-fg-faint">{LEVEL_LABEL[ev.level] ?? ev.level}</span>
                </div>
                {ev.description ? (
                  <p className="mt-1 truncate text-[12px] text-fg-muted">{ev.description}</p>
                ) : null}
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                <Toggle checked={ev.enabled} onChange={(next) => toggle(ev, next)} label={ev.enabled ? "on" : "off"} />
                <Link
                  href={`/settings/alerts/new?recipe=${EVALUATOR_RECIPE}&score=${encodeURIComponent(ev.score_name)}&name=${encodeURIComponent(ev.name)}`}
                  className="btn-ghost text-[12px]"
                  title="Create an alert that fires when this evaluator fails a live run"
                >
                  Alert on fail
                </Link>
                <button onClick={() => setModal({ open: true, editing: ev })} className="btn-ghost text-[12px]">
                  Edit
                </button>
                <button onClick={() => remove(ev)} className="btn-ghost text-[12px]" title="Delete">
                  ✕
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      <AddColumnModal
        open={modal.open}
        editing={modal.editing}
        onClose={closeModal}
        initialMode={mode}
        onSaved={(ev) => {
          setCreated(mode ? ev.name : undefined);
          reload();
        }}
      />
    </section>
  );
}
