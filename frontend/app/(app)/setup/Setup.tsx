"use client";

import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import { Badge } from "@/app/components/ui";
import { DocLink } from "@/app/components/DocLink";
import { ConnectAgent, Copy } from "./ConnectAgent";
import { replayCommands } from "./workflow";

type Milestone = {
  name: string;
  first_at: string | null;
  sample: boolean | null;
  trace_id?: string | null;
  agent?: string;
  case_id?: string;
  verified?: boolean;
  gate_id?: string;
  status?: string;
  pr?: number;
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
        if (!live.some((m) => m.pr && m.status === "PASS")) {
          timer = setTimeout(check, live.some((m) => m.name === "first_trace_received") ? 20000 : 5000);
        }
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
    <li id={number === 4 ? "replay" : undefined} className="scroll-mt-20 p-4 sm:p-6">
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

export function Setup({ projectId, userId, canCreateKey, linked }: {
  projectId?: string; userId?: string | null; canCreateKey?: boolean; linked?: { id: string; agent: string };
}) {
  const { items, error, retry } = useMilestones(projectId);
  const trace = items?.find((m) => m.name === "first_trace_received");
  const checked = items?.some((m) => m.name === "first_check_completed");
  const failure = items?.find((m) => m.name === "source_failure_confirmed");
  const firstGate = items?.find((m) => m.name === "ci_check_completed");
  const [chosen, setChosen] = useState<string>();
  const agent = (chosen ?? linked?.agent ?? failure?.agent ?? trace?.agent ?? "").trim();
  // Returning from a case should restore the module the user typed for this agent.
  // Keep only the entrypoint in this tab. The connection key never enters storage.
  const storageKey = projectId && agent ? JSON.stringify(["tracely.setup", projectId, userId, agent]) : "";
  const [entry, setEntry] = useState({ key: "", value: "" });
  useEffect(() => {
    if (!storageKey) return;
    try {
      setEntry({ key: storageKey, value: sessionStorage.getItem(storageKey) ?? "" });
    } catch { /* Browser storage is optional. */ }
  }, [storageKey]);
  const entrypoint = entry.key === storageKey ? entry.value : "";
  function setEntrypoint(value: string) {
    setEntry({ key: storageKey, value });
    if (!storageKey) return;
    try {
      if (replayCommands(agent, value.trim())) sessionStorage.setItem(storageKey, value);
      else sessionStorage.removeItem(storageKey);
    } catch { /* Still allow copy for this visit. */ }
  }
  const scoped = agent === failure?.agent && (!linked || linked.id === failure.case_id) ? failure : undefined;
  const caseId = linked?.agent === agent ? linked.id : scoped?.case_id;
  const commands = replayCommands(agent, entrypoint.trim(), caseId);
  const failing = "/traces?filter=failing" + (agent ? "&agentSlug=" + encodeURIComponent(agent) : "");
  const caseUrl = caseId ? "/cases/" + encodeURIComponent(caseId) : "/cases";
  const reproduced = items?.some((m) => m.name === "case_reproduced");
  const verified = items?.some((m) => m.name === "candidate_verified");
  const connect = <ConnectAgent canCreateKey={canCreateKey} />;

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
          Open a failing conversation, inspect the tool output and choose <b>Promote to regression test</b>.
          Review the expected behavior. A draft needs a check that catches the original failure.
        </p>
        <div className="flex flex-wrap items-center gap-3">
          <Link href={failing} className="btn-ghost">View failing traces</Link>
          {failure ? <Link href={caseUrl} className="text-signal hover:underline">{caseId ? "Review regression test →" : "Regression cases"}</Link>
            : <Link href="/demo" className="text-signal hover:underline">Inspect a sample failure</Link>}
        </div>
      </Step>
      <Step number={4} title="Verify your fix" status={scoped?.verified && <Badge variant="ok">Candidate verified</Badge>}>
        <div className="grid gap-3 sm:grid-cols-2">
          <label>Agent slug
            <input className="input mt-1 w-full" value={chosen ?? agent} placeholder="support-agent"
              onChange={(e) => setChosen(e.target.value)} />
          </label>
          <label>Python entrypoint
            <input className="input mt-1 w-full" value={entrypoint} placeholder="my_app.agent:run"
              onChange={(e) => setEntrypoint(e.target.value)} />
          </label>
        </div>
        <p>Use a module:function that accepts the original input. Set TRACELY_API and TRACELY_KEY locally.
          {caseId ? " Test this case before and after your fix." : " The command runs every promoted case for this agent."}
          {" "}Expect the original to fail and the fix to pass.</p>
        {commands ? (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-line bg-ink-900 p-3">
            <code className="text-xs text-fg [overflow-wrap:anywhere]">{commands.local}</code>
            <Copy key={commands.local} label="Copy replay" value={commands.local} />
          </div>
        ) : <p className="text-xs" role="status">Enter an agent slug and Python entrypoint to generate replay and CI commands.</p>}
        <p className="text-xs">A missing recorded call needs a fresh run with the same input.
          {" "}<Link href={caseUrl} className="text-signal">Compare runs and update the recording →</Link></p>
        {(reproduced || verified) && <p className="text-xs">Workspace milestones · {[reproduced && "Failure reproduced", verified && "First fix verified"].filter(Boolean).join(" · ")}</p>}
      </Step>
      <Step number={5} title="Block it in CI" status={scoped?.pr && <Badge variant={scoped.status === "PASS" ? "ok" : "fail"}>PR #{scoped.pr} · {scoped.status}</Badge>}>
        <p>Add TRACELY_API and TRACELY_KEY as repository secrets. Save the workflow below and open a pull request.
          It checks every promoted case for this agent. Fork and Dependabot PRs skip this job.</p>
        {!commands && <p className="text-xs">Fill in both fields above to see the GitHub workflow.</p>}
        {commands && <details>
          <summary className="mb-2 w-fit cursor-pointer text-signal hover:underline">Show GitHub workflow</summary>
          <p className="mb-2 text-xs">Requires SDK 0.7.2 or newer. Adjust the requirements.txt install step for your project.</p>
          <div className="overflow-hidden rounded-lg border border-line bg-ink-900">
            <div className="hairline flex flex-wrap items-center justify-between gap-2 px-4 py-2">
              <code className="text-xs">.github/workflows/tracely.yml</code>
              <Copy key={commands.workflow} label="Copy workflow" value={commands.workflow} />
            </div>
            <pre tabIndex={0} aria-label="GitHub workflow" className="overflow-x-auto p-4 font-mono text-xs leading-relaxed text-fg"><code>{commands.workflow}</code></pre>
          </div>
        </details>}
        <p>Require <code>tracely/regression-gate</code> in branch protection to block merges.</p>
        <div className="flex flex-wrap items-center gap-3" role="status">
          {scoped?.gate_id ? <Link className="btn-primary" href={`/gates/${encodeURIComponent(scoped.gate_id)}`}>Review PR check →</Link> :
            firstGate?.gate_id && <Link className="text-signal" href={`/gates/${encodeURIComponent(firstGate.gate_id)}`}>First workspace gate · {firstGate.status}</Link>}
          <Link href="/gates" className="btn-ghost">CI gates</Link>
          <button type="button" className="text-signal hover:underline" onClick={retry}>Refresh progress</button>
          <DocLink path="/cli" />
        </div>
      </Step>
    </ol>
  );
}
