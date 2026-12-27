"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import type { CostReport } from "@/app/lib/costs";
import { fmtUsd } from "@/app/lib/usage";

type Result = {
  calls: number;
  eligible: number;
  usd: number;
  month_usd: number;
  start: string;
  end: string;
  models: {
    model: string; source: string; calls: number; usd: number;
    input: number | null; output: number | null; cache_read: number | null; cache_write: number | null;
  }[];
};
type Preview = Result & { preview: string | null };
type RecordEntry = Result & { id: string; actor: string | null; at: string };

const date = (value: string) => new Date(value).toLocaleString();

function Rates({ models }: Pick<Result, "models">) {
  return (
    <ul className="my-2 max-h-44 divide-y divide-line overflow-y-auto">
      {models.map(m => (
        <li key={m.model} className="flex flex-wrap items-baseline justify-between gap-1 py-2">
          <div className="min-w-0">
            <b className="break-all">{m.model}</b> · {m.source}
            <p className="text-fg-muted">
              USD per million tokens · {m.input ?? "—"} in / {m.output ?? "—"} out
              {m.cache_read != null && ` / ${m.cache_read} cache read`}
              {m.cache_write != null && ` / ${m.cache_write} cache write`}
            </p>
          </div>
          <span className="tabular-nums">{m.calls} calls · +{fmtUsd(m.usd)}</span>
        </li>
      ))}
    </ul>
  );
}

export function CostRecovery({ costs }: { costs: CostReport }) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [history, setHistory] = useState<RecordEntry[]>();
  const [review, setReview] = useState<{ key: string; data: Preview }>();
  const scope = costs.recovery;
  if (!costs.can_edit || !scope) return null;
  const { start, end, can_apply } = scope;
  const key = JSON.stringify([costs.project_id, start, end, costs.model_rates]);
  const preview = review?.key === key ? review.data : undefined;
  const { calls, unpriced_calls } = costs.application;
  const priced = calls - unpriced_calls;

  async function request(action: "preview" | "apply" | "history") {
    if (action === "apply" && !preview?.preview) return;
    setBusy(true);
    setError("");
    setMessage("");
    if (action !== "history") setReview(undefined);
    try {
      const res = await fetch("/api/trends/costs/recovery", {
        method: action === "history" ? "GET" : "POST",
        headers: { "Content-Type": "application/json", "X-Expected-Project": costs.project_id },
        body: action === "history" ? undefined : JSON.stringify({
          action, start, end, confirmation: action === "apply" ? preview?.preview : undefined,
        }),
        cache: "no-store",
      });
      if (res.status === 409) {
        setReview(undefined);
        setError("Workspace, calls or rates changed. Reload and preview again.");
        return;
      }
      if (res.status === 422) {
        setError("Choose a shorter period with at most 5,000 unpriced calls with usage.");
        return;
      }
      if (res.status === 403) {
        setError("Only workspace owners and admins can recover costs.");
        return;
      }
      if (!res.ok) throw new Error();
      const result = await res.json();
      if (action === "history") setHistory(result);
      if (action === "preview") setReview({ key, data: result });
      if (action === "apply") {
        setHistory(undefined);
        setMessage(`Saved estimates for ${result.calls} calls (+${fmtUsd(result.usd)}). See recovery history for details.`);
        router.refresh();
      }
    } catch {
      setError(action === "apply" ? "Couldn’t confirm the update. Check recovery history before retrying."
        : "Couldn’t load cost recovery. Please retry.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <details className="px-5 pb-4 text-xs">
      <summary className="w-fit cursor-pointer text-signal">Recover missing costs</summary>
      <p className="my-3 leading-relaxed text-fg-muted">
        Estimate earlier calls in this period using today’s catalog or your custom prices. Calls need a model and token counts.
        Existing costs, including zero, stay unchanged. {!can_apply && "ClickHouse supports previews only."}
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" className="btn-ghost border border-line" disabled={busy}
          onClick={() => request("preview")}>Preview estimates</button>
        <button type="button" className="btn-ghost" disabled={busy}
          onClick={() => history ? setHistory(undefined) : request("history")}>
          {history ? "Hide history" : "Recovery history"}
        </button>
      </div>
      <div role="status" className="mt-2">
        {busy ? "Working…" : message}
        {preview && (preview.calls === 0
          ? "No missing costs match available prices in this period."
          : <>
            <p className="mt-3 font-medium">+{fmtUsd(preview.usd)} across {preview.calls} of {preview.eligible} eligible calls</p>
            <p className="mt-1 text-fg-muted">
              {date(preview.start)} – {date(preview.end)} · {priced} → {priced + preview.calls} of {calls} calls priced
              {preview.eligible > preview.calls && " · Preview again after applying for the next batch."}
            </p>
            <Rates models={preview.models} />
            {can_apply && preview.preview && <>
              <p className="mb-2 text-fg-muted">
                Applying permanently adds {fmtUsd(preview.month_usd)} to this month’s spend and can trigger budget alerts.
              </p>
              <button type="button" className="btn-primary" disabled={busy}
                onClick={() => request("apply")}>Apply estimates (+{fmtUsd(preview.usd)})</button>
            </>}
          </>)}
      </div>
      {error && <p className="mt-2 text-fail" role="alert">{error}</p>}
      {history && (
        <section className="mt-3 border-t border-line pt-3">
          <p className="text-fg-muted">{history.length ? "Recent workspace recoveries" : "No recoveries yet."}</p>
          {history.map(h => (
            <details key={h.id} className="mt-2">
              <summary className="cursor-pointer break-words">{date(h.at)} · {h.actor || "Workspace admin"} · {h.calls} calls · +{fmtUsd(h.usd)}</summary>
              <p className="mt-2 text-fg-muted">{date(h.start)} – {date(h.end)}</p>
              <Rates models={h.models} />
            </details>
          ))}
        </section>
      )}
    </details>
  );
}
