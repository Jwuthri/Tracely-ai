"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { formatTimeAgo } from "@/app/components/TimeAgo";

const path = "/api/project/ingestion";
const guidance = {
  invalid_payload: "Invalid OTLP payload (400). Check protobuf or JSON encoding and gzip compression.",
  too_large: "Batch too large (413). Reduce the exporter batch size, including uncompressed bytes.",
  encoding: "Unsupported compression (415). Use gzip or disable compression.",
  quota: "Trace limit reached (429). Review this workspace’s monthly usage.",
  delivery: "Delivery failed. Check the API, blob storage and queue before resending.",
  worker: "Worker attempt failed. Check retries, blob access and trace storage.",
};
const results = {
  verified: "Verified. The worker stored the check span and Tracely read it back.",
  no_key: "This project has no ingest key. Check API keys or contact your administrator.",
  unauthorized: "Tracely rejected the project key. Check the active ingest keys.",
  quota: guidance.quota,
  delivery_failed: "Delivery unconfirmed. Check the API, blob storage and queue, then retry.",
  read_failed: "Accepted, but the trace store could not be read. Check storage availability.",
  pending: "Accepted, but the span did not appear within 8 seconds. Check worker backlog and retry.",
  cooldown: "This project can run one check every 30 seconds. Try again shortly.",
  unavailable: "The check could not start. Check Redis availability and retry.",
  failed: "Could not reach the diagnostics service. Reload the page and try again.",
};
type Agent = {
  agent_id: string;
  slug: string;
  last_trace_id: string | null;
  last_received_at: string | null;
  sdk: string | null;
  inactive: boolean;
};
export type Snapshot = {
  project_id: string;
  as_of: string;
  warning_minutes: number | null;
  agents: Agent[] | null;
  errors: { code: keyof typeof guidance; at: string }[] | null;
};
type Check = { status: keyof typeof results; checked_at?: string };
const intervals = new Map([[5, "5 minutes"], [15, "15 minutes"], [60, "1 hour"], [360, "6 hours"],
  [1440, "1 day"], [4320, "3 days"], [10080, "1 week"], [43200, "30 days"]]);

function utc(ts: string) {
  return new Date(ts).toISOString().slice(0, 19).replace("T", " ") + " UTC";
}

export function IngestionPanel({ initial }: { initial: Snapshot }) {
  const [data, setData] = useState(initial);
  const [stale, setStale] = useState(false);
  const [changed, setChanged] = useState(false);
  const [save, setSave] = useState<"saving" | "error" | null>(null);
  const [check, setCheck] = useState<Check | "running" | null>(null);
  const read = useRef<AbortController | null>(null);
  const request = useCallback(async (method: "GET" | "POST" | "PUT", init?: RequestInit) => {
    const response = await fetch(path + (method === "POST" ? "/check" : ""), {
      ...init, method, cache: "no-store",
      headers: { "X-Expected-Project": initial.project_id, "Content-Type": "application/json" },
    });
    if ([401, 403, 409].includes(response.status)) setChanged(true);
    if (!response.ok) throw new Error("Diagnostics unavailable");
    return response.json();
  }, [initial.project_id]);

  const refresh = useCallback(async () => {
    read.current?.abort();
    const controller = new AbortController();
    read.current = controller;
    try {
      const next: Snapshot = await request("GET", { signal: controller.signal });
      if (controller.signal.aborted) return;
      if (next.project_id !== initial.project_id) return setChanged(true);
      setData(next);
      setStale(false);
    } catch {
      if (!controller.signal.aborted) setStale(true);
    } finally {
      if (read.current === controller) read.current = null;
    }
  }, [initial.project_id, request]);

  useEffect(() => {
    if (changed || save === "saving") return;
    const tick = () => {
      if (!document.hidden && !read.current) void refresh();
    };
    const id = window.setInterval(tick, 15000);
    document.addEventListener("visibilitychange", tick);
    return () => {
      window.clearInterval(id);
      document.removeEventListener("visibilitychange", tick);
      read.current?.abort();
      read.current = null;
    };
  }, [changed, refresh, save]);

  async function setWarning(minutes: number | null) {
    setSave("saving");
    try {
      const saved = await request("PUT", { body: JSON.stringify({ warning_minutes: minutes }) });
      setData(current => ({ ...current, warning_minutes: saved.warning_minutes }));
      await refresh();
      setSave(null);
    } catch {
      setSave("error");
    }
  }

  async function runCheck() {
    setCheck("running");
    try {
      const result = await request("POST");
      setCheck(result);
      void refresh();
    } catch {
      setCheck({ status: "failed" });
    }
  }

  if (changed) {
    return <p role="alert" className="text-sm text-warn">Your session or workspace changed.{" "}
      <a className="text-signal hover:underline" href="/settings/ingestion">Reload diagnostics</a>
    </p>;
  }

  const now = Date.parse(data.as_of);
  const minutes = data.warning_minutes;
  const inactive = data.agents?.filter(a => a.inactive).length ?? 0;
  const busy = check === "running" || save === "saving";
  return (
    <div className="space-y-5 text-[13px]">
      <section className="card p-5">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="min-w-0 flex-1 basis-72">
            <h2 className="text-[15px] font-semibold">Connection check</h2>
            <p className="mt-1 leading-relaxed text-fg-muted">
              Tracely sends one internal span with a project key through <code>/v1/traces</code>,
              the queue and worker, then reads it from storage. This server-side check skips the
              public network and your agent’s SDK configuration.
            </p>
          </div>
          <button type="button" className="btn-primary" disabled={busy} onClick={runCheck}>
            {check === "running" ? "Checking…" : "Check connection"}
          </button>
        </div>
        <div role="status">
          {check && check !== "running" && (
            <p className={`mt-3 ${check.status === "verified" ? "text-ok" : "text-warn"}`}>
              {results[check.status] ?? results.failed}{" "}
              {check.checked_at && <time className="text-xs text-fg-muted" dateTime={check.checked_at}>{utc(check.checked_at)}</time>}
            </p>
          )}
        </div>
      </section>

      {stale && <p role="alert" className="text-warn">Refresh failed. Showing data from {utc(data.as_of)}. Retrying automatically.</p>}

      <section className="card">
        <div className="hairline flex flex-wrap items-center justify-between gap-3 px-5 py-4">
          <div>
            <h2 className="text-[15px] font-semibold">Agent activity</h2>
            <p className="mt-1 text-xs text-fg-muted">Updates every 15s. Sample, emulated and internal spans are excluded.</p>
          </div>
          <button type="button" onClick={refresh} disabled={busy} className="btn-ghost">Refresh</button>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3 hairline px-5 py-4">
          <div>
            <label htmlFor="warning" className="font-medium">Warn after inactivity</label>
            <p className="mt-1 text-xs text-fg-muted">Everyone in this project sees warnings here for agents with retained traces. No notifications.</p>
            {save === "error" && <p className="mt-1 text-warn" role="alert">Could not save this setting. Try again.</p>}
          </div>
          <select id="warning" className="input max-w-40 cursor-pointer transition-colors hover:border-signal/40"
            disabled={busy} value={minutes ?? ""} onChange={e => setWarning(Number(e.target.value) || null)}>
            <option value="">Off</option>
            {minutes && !intervals.has(minutes) && <option value={minutes}>{minutes} minutes</option>}
            {Array.from(intervals, ([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </div>
        {data.agents === null ? (
          <p role="alert" className="px-5 py-4 text-warn">Trace storage is unavailable. Activity and inactivity warnings are unknown.</p>
        ) : (
          <>
            {inactive > 0 && <p role="status" className="hairline bg-warn/5 px-5 py-3 text-warn">
              {inactive} {inactive === 1 ? "agent is" : "agents are"} inactive. Confirm traffic is expected and check exporter logs.
            </p>}
            {data.agents.length > 0 && <>
              <div aria-hidden="true" className="hairline hidden grid-cols-3 gap-4 bg-ink-900/50 px-5 py-2 text-xs text-fg-muted sm:grid">
                <span>Agent</span><span>Last trace received</span><span>OTel SDK</span>
              </div>
              <ul className="divide-y divide-line/60">
              {data.agents.map(agent => (
                <li key={agent.agent_id} className="grid gap-2 px-5 py-3 sm:grid-cols-3 sm:items-center sm:gap-4">
                  <div className="min-w-0 break-words font-medium">
                    {agent.slug}
                    {agent.inactive && <span className="ml-2 text-xs text-warn">Inactive</span>}
                  </div>
                  <div className="text-fg-muted">
                    <div className="text-xs sm:sr-only">Last trace received</div>
                    {agent.last_received_at && agent.last_trace_id ? (
                      <Link href={`/traces/${encodeURIComponent(agent.last_trace_id)}`} prefetch={false} className="block py-0.5 text-signal hover:underline">
                        <time dateTime={agent.last_received_at}>{formatTimeAgo(agent.last_received_at, now)}</time> ↗
                        <span className="block text-[11px] tabular-nums text-fg-muted">{utc(agent.last_received_at)}</span>
                      </Link>
                    ) : <span>No retained trace</span>}
                  </div>
                  <div className="break-words text-fg-muted">
                    <span className="text-xs sm:sr-only">OTel SDK </span>{agent.sdk ?? "Unavailable"}
                  </div>
                </li>
              ))}
              </ul>
            </>}
            {!data.agents.some(a => a.last_received_at) && (
              <p className="px-5 py-4 text-fg-muted">No agent traces to show yet. Run your agent and flush the exporter, then refresh.</p>
            )}
          </>
        )}
      </section>

      <section className="card p-5">
        <h2 className="text-[15px] font-semibold">Ingestion errors <span className="ml-1 text-xs font-normal text-fg-muted">Last 24 hours</span></h2>
        {data.errors === null ? <p className="mt-2 text-warn">Error history is unavailable. Check Redis connectivity.</p>
          : data.errors.length === 0 ? <p className="mt-2 text-fg-muted">No ingestion errors recorded.</p>
          : <ul className="mt-2 divide-y divide-line/60">
              {data.errors.map(error => <li key={error.code} className="flex flex-wrap justify-between gap-2 py-2">
                <span className="text-warn">{guidance[error.code]}</span>
                <time className="text-xs text-fg-muted" dateTime={error.at}>{utc(error.at)}</time>
              </li>)}
            </ul>}
        <p className="mt-2 text-xs leading-relaxed text-fg-muted">
          Last failure per error type, including checks and retries. Requests with invalid credentials and failures
          before reaching Tracely cannot be attributed to this project.
        </p>
        <details className="mt-4 border-t border-line/60 pt-3">
          <summary className="cursor-pointer py-1 font-medium transition-colors hover:text-signal">Missing traces?</summary>
          <ol className="mt-2 list-decimal space-y-1 pl-5 leading-relaxed text-fg-muted">
            <li>Match the exporter key to this project in <Link className="text-signal hover:underline" href="/settings/api-keys">API keys</Link>.</li>
            <li>Check that OTLP/HTTP reaches <code>/v1/traces</code> on the API host. With the Tracely SDK, supply just the API base URL.</li>
            <li>Run a request, end the spans and flush before exit. Check exporter logs for authentication errors, timeouts or dropped batches.</li>
          </ol>
        </details>
      </section>
    </div>
  );
}
