"use client";

import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import { Badge } from "@/app/components/ui";
import { ConnectAgent } from "./ConnectAgent";

type Milestone = {
  name: string;
  first_at: string | null;
  sample: boolean | null;
  trace_id?: string | null;
};

function useMilestones(projectId?: string) {
  const [items, setItems] = useState<Milestone[] | null>(null);
  const [error, setError] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const abort = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    let pending = false;
    async function check() {
      if (pending || document.hidden) return;
      pending = true;
      clearTimeout(timer);
      try {
        const response = await fetch("/api/onboarding", { cache: "no-store", signal: abort.signal });
        if (!response.ok) throw new Error();
        const data = await response.json();
        if (data.project_id && projectId && data.project_id !== projectId) throw new Error();
        // Never infer activation from raw counts, copied keys, page visits or unlabelled rows.
        const live: Milestone[] = data.milestones.filter((m: Milestone) => m.first_at && m.sample === false);
        if (abort.signal.aborted) return;
        setError(false);
        setItems(live);
        if (!live.some((m) => m.name === "first_trace_received")) timer = setTimeout(check, 5000);
      } catch {
        if (!abort.signal.aborted) setError(true);
      } finally {
        pending = false;
      }
    }
    check();
    document.addEventListener("visibilitychange", check);
    return () => {
      abort.abort();
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", check);
    };
  }, [projectId, attempt]);

  return { items, error, retry: () => setAttempt((n) => n + 1) };
}

function Step({ number, title, status, children }: {
  number: number;
  title: string;
  status?: ReactNode;
  children: ReactNode;
}) {
  return (
    <li className="p-4 sm:p-6">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <h2 className="flex items-center gap-3 text-base font-semibold">
          <span aria-hidden className="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-signal/10 font-mono text-xs text-signal">
            {number}
          </span>
          {title}
        </h2>
        {status}
      </div>
      <div className="mt-3 space-y-3 text-sm leading-relaxed text-fg-muted sm:pl-10">{children}</div>
    </li>
  );
}

export function Setup({ projectId, ingestKey }: { projectId?: string; ingestKey?: string }) {
  const { items, error, retry } = useMilestones(projectId);
  const trace = items?.find((m) => m.name === "first_trace_received");
  const checked = items?.some((m) => m.name === "first_check_completed");
  const failure = items?.some((m) => m.name === "source_failure_confirmed");
  const connect = <ConnectAgent ingestKey={ingestKey} />;

  return (
    <ol aria-label="Setup steps" className="card divide-y divide-line">
      <Step number={1} title="Connect your agent" status={trace && <Badge variant="ok">Connected</Badge>}>
        {trace ? (
          <details>
            <summary className="mb-2 w-fit cursor-pointer text-signal hover:underline">Show connection instructions</summary>
            {connect}
          </details>
        ) : connect}
      </Step>
      <Step number={2} title="See your first live trace">
        <div role="status">
          {error ? (
            <p className="text-warn">Couldn’t check setup progress. <button onClick={retry} className="underline">Retry</button></p>
          ) : trace?.first_at ? (
            <p className="text-ok">
              First live trace received <time dateTime={trace.first_at}>{new Date(trace.first_at).toLocaleString()}</time>.
              {checked && " First evaluation complete."}
            </p>
          ) : items ? (
            <p>Waiting for a live trace. Run your agent once and this page will update automatically.</p>
          ) : "Checking for live traces…"}
        </div>
        <div className="flex flex-wrap items-center gap-3">
          {trace?.trace_id && (
            <Link href={`/traces/${encodeURIComponent(trace.trace_id)}`} className="btn-primary">Open first trace</Link>
          )}
          {trace && <Link href="/traces" className="btn-ghost">Browse traces</Link>}
          <Link href="/settings/ingestion" className="text-signal hover:underline">Ingestion diagnostics</Link>
        </div>
      </Step>
      <Step number={3} title="Investigate your first failure" status={failure && <Badge variant="ok">Failure confirmed</Badge>}>
        <p>
          Open a failing conversation and compare the tool output with the agent’s reply.
          Promote the failing trace to a regression test to confirm the failure.
        </p>
        <div className="flex flex-wrap items-center gap-3">
          <Link href="/traces?filter=failing" className="btn-ghost">View failing traces</Link>
          {failure ? <Link href="/cases" className="text-signal hover:underline">Regression cases</Link>
            : <Link href="/demo" className="text-signal hover:underline">Inspect a sample failure</Link>}
        </div>
      </Step>
    </ol>
  );
}
