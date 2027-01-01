"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

type Change = {
  kind: "tools" | "llm";
  position: number;
  before: string | null;
  after: string | null;
  fields: string[];
};
type Preview = { confirmation: string; changes: Change[]; previous_available: boolean; judges: string[] };

function describe(change: Change) {
  const { before, after, fields } = change;
  if (!before) return "Add " + after;
  if (!after) return "Remove " + before;
  if (before !== after) return before + " → " + after;
  return "Update " + after + (fields.length ? " · " + fields.join(", ") : "");
}

export function RecordingReview({ caseId, traceId, version }: {
  caseId: string; traceId: string; version: number;
}) {
  const router = useRouter();
  const [preview, setPreview] = useState<Preview>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);

  async function review(confirmation?: string) {
    setBusy(true);
    setError("");
    try {
      const response = await fetch(`/api/cases/${encodeURIComponent(caseId)}/recording`, {
        method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ trace_id: traceId, case_version: version, confirmation }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(typeof result?.detail === "string" ? result.detail : "Recording review unavailable.");
      if (confirmation) {
        if (result.verdict !== "PASS" || result.case_version !== version + 1) throw new Error("Refresh to check the case version.");
        setSaved(true);
        router.refresh();
      } else {
        if (!result.confirmation || !Array.isArray(result.changes)) throw new Error("Preview unavailable.");
        setPreview(result);
      }
    } catch (cause) {
      setPreview(undefined);
      setError(cause instanceof Error ? cause.message : "Couldn’t review the recording. Refresh to try again.");
    } finally {
      setBusy(false);
    }
  }

  if (saved) return <p role="status" className="mt-3 text-sm text-ok">Candidate verified. Replay v{version + 1} to check the new recording.</p>;
  return (
    <div className="mt-4 space-y-3 rounded-lg border border-line p-3 text-[13px]">
      <p className="font-semibold">Update recorded calls from this run</p>
      {preview ? <>
        <p className="text-fg-muted">v{version} → v{version + 1} · The original failure and expectations stay the same.
          {!preview.previous_available && " The previous recording is unavailable. All replacement calls are listed."}</p>
        <ul aria-label="Recording changes" className="max-h-52 divide-y divide-line overflow-y-auto">
          {preview.changes.map((change) => (
            <li key={change.kind + change.position} className="flex gap-3 py-2">
              <span className="shrink-0 text-fg-muted">{change.kind === "tools" ? "Tool" : "Model"} {change.position}</span>
              <code className="break-all">{describe(change)}</code>
            </li>
          ))}
        </ul>
        <p>The candidate must pass again to save. Run replay afterward to test your code with the new recording.</p>
        {preview.judges.length > 0 && <p className="text-warn">Rechecking these judges may incur charges · {preview.judges.join(", ")}</p>}
        <div className="flex flex-wrap gap-2">
          <button className="btn-primary" disabled={busy} onClick={() => review(preview.confirmation)}>
            {busy ? "Verifying…" : "Verify and save recording"}
          </button>
          <button className="btn-ghost" disabled={busy} onClick={() => setPreview(undefined)}>Cancel</button>
        </div>
      </> : <>
        <p className="text-fg-muted">If your fix added a call, use a fresh run to supply the missing response.</p>
        <button className="btn-ghost" disabled={busy} onClick={() => review()}>{busy ? "Checking…" : "Preview recording changes"}</button>
      </>}
      {error && <p role="alert" className="text-warn">{error}</p>}
    </div>
  );
}
