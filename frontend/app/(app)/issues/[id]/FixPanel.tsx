"use client";

import { useCallback, useEffect, useState } from "react";
import { DocLink } from "@/app/components/DocLink";
import { TimeAgo } from "@/app/components/TimeAgo";
import type { Fix } from "../types";

type Proposal = NonNullable<Fix["proposal"]>;
const LIVE = ["draft", "open"];
const WORKING = ["PENDING", "RUNNING", "OPENING"];

const color = (line: string) =>
  line.startsWith("+++") || line.startsWith("---") || line.startsWith("@@")
    ? "text-fg-muted"
    : line.startsWith("+")
    ? "bg-ok/10 text-ok"
    : line.startsWith("-")
    ? "bg-fail/10 text-fail"
    : "";

function Review({ p }: { p: Proposal }) {
  const { traces = [], files = [] } = p.evidence;
  return (
    <>
      <h3 className="font-semibold text-fg">Diagnosis · AI analysis</h3>
      <p className="whitespace-pre-wrap">{p.diagnosis}</p>
      <details>
        <summary>
          Evidence · traces used: {traces.length} · files read: {files.length}
        </summary>
        <ul className="space-y-1">
          {traces.map((t) => (
            <li key={t}>
              <a className="ilink" href={`/traces/${encodeURIComponent(t)}`}>
                Trace {t.slice(0, 16)} ↗
              </a>
            </li>
          ))}
          {files.map((f) => (
            <li key={f}>
              <code>{f}</code>
            </li>
          ))}
        </ul>
      </details>
      {p.diff && (
        // Wrapped, never scrolled sideways: a long line must not push text out of the reviewer's sight.
        <pre aria-label="Proposed changes" className="rounded-lg border border-line bg-ink-900 p-3 font-mono text-[12px] leading-relaxed text-fg">
          {p.diff.replace(/\n$/, "").split("\n").map((line, i) => (
            <div key={i} className={`whitespace-pre-wrap break-all ${color(line)}`}>
              {line || " "}
            </div>
          ))}
        </pre>
      )}
    </>
  );
}

function PullRequest({ pr, cases }: { pr: NonNullable<Proposal["pull_request"]>; cases: number }) {
  const commit = pr.commit.slice(0, 7);
  return (
    <div className="space-y-2">
      <p>
        <a className="ilink" href={pr.url} target="_blank" rel="noreferrer">
          Pull request #{pr.number} ↗
        </a>{" "}
        <span className="itag">{pr.state}</span>
      </p>
      {pr.gate ? (
        <p className={pr.gate.verified ? "text-ok" : pr.gate.status === "FAIL" ? "text-fail" : ""}>
          <a className="ilink" href={`/gates/${pr.gate.id}`}>
            CI gate · {pr.gate.status.toLowerCase().replaceAll("_", " ")} ↗
          </a>{" "}
          {pr.gate.verified
            ? `Verified: this issue’s regression cases passed on ${commit}.`
            : pr.gate.cases
            ? `Not verified on ${commit}: ${pr.gate.passed} of ${cases} regression cases passed.`
            : `Not verified: this run has not tested the issue’s regression cases on ${commit}.`}
        </p>
      ) : (
        <p>Not verified yet. No CI gate has run on {commit}.</p>
      )}
      {!cases && (
        <p className="text-warn">
          This issue has no regression case the gate can run, so it can’t test the fix.{" "}
          <a className="ilink" href="#examples">
            Choose examples ↓
          </a>
        </p>
      )}
    </div>
  );
}

/** From an issue to a draft pull request. Nothing reaches GitHub before "Open draft pull request". */
export function FixPanel({ issue, initial }: { issue: string; initial: Fix }) {
  const [fix, setFix] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const p = fix.proposal;
  const working = !!p && WORKING.includes(p.status);
  const url = `/api/issues/${encodeURIComponent(issue)}/fix`;

  const call = useCallback(async (path: string, method: string) => {
    setError("");
    try {
      const r = await fetch(path, { method, cache: "no-store" });
      const data = await r.json();
      if (!r.ok) throw Error(typeof data.detail === "string" ? data.detail : "Something went wrong. Try again.");
      setFix(data);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not reach the server.");
      return false;
    }
    return true;
  }, []);

  async function act(path: string) {
    setBusy(true);
    // A refusal can change the proposal too (out of date, already open): show where it stands.
    if (!(await call(path, "POST"))) {
      const r = await fetch(url, { cache: "no-store" }).catch(() => null);
      if (r?.ok) setFix(await r.json());
    }
    setBusy(false);
  }

  useEffect(() => {
    if (!working) return;
    const timer = setInterval(() => call(url, "GET"), 3000);
    return () => clearInterval(timer);
  }, [working, url, call]);

  const live = initial.proposal?.pull_request;
  const follow = !!live && !["merged", "untracked"].includes(live.state);
  useEffect(() => {
    if (follow) call(`${url}/refresh`, "POST");
  }, [follow, url, call]);

  const again = p && ["READY", "NO_FIX", "FAILED"].includes(p.status);
  const closed = p?.pull_request && !LIVE.includes(p.pull_request.state);
  const ask = (
    <button className={again ? "btn-ghost" : "btn-primary"} disabled={busy} onClick={() => act(url)}>
      {again || closed ? "Propose another fix" : "Propose a fix"}
    </button>
  );
  const ready = fix.repository && fix.has_key;
  return (
    <section className="ipanel space-y-3" aria-busy={working || busy}>
      <div className="ibar">
        <h2>Fix pull request</h2>
        <DocLink path="/product/fix-pull-requests" />
      </div>
      {error && (
        <p role="alert" className="text-fail">
          {error}
        </p>
      )}
      {!fix.repository && (
        <p>
          To propose a fix, Tracely needs to read this agent’s code. An owner or admin can{" "}
          <a className="ilink" href="/settings/github">
            connect its repository →
          </a>
        </p>
      )}
      {!fix.has_key && (
        <p>
          Proposing a fix uses your own model provider, and this workspace has no OpenRouter key.{" "}
          <a className="ilink" href="/settings/api-keys">
            Add a key →
          </a>
        </p>
      )}
      {working && (
        <p role="status">
          {p.status === "OPENING"
            ? "Opening the pull request…"
            : "Reading the traces and the code. This usually takes a few minutes, and you can leave this page."}
        </p>
      )}
      {p && !working && (
        <>
          {p.error && p.error !== error && <p className={p.status === "FAILED" ? "text-fail" : "text-warn"}>{p.error}</p>}
          {p.status === "NO_FIX" && <p className="text-warn">No change to these files would fix this issue.</p>}
          {p.pull_request && <PullRequest pr={p.pull_request} cases={fix.cases} />}
          {error && p.pull_request && LIVE.includes(p.pull_request.state) && (
            <button
              className="btn-ghost"
              disabled={busy}
              onClick={() =>
                confirm(`Stop following pull request #${p.pull_request!.number}? Nothing changes on GitHub.`) &&
                act(`${url}/${encodeURIComponent(p.id)}/untrack`)
              }
            >
              Stop following this pull request
            </button>
          )}
          {p.diagnosis && <Review p={p} />}
          {p.status === "READY" && (
            <>
              <p>
                Written <TimeAgo ts={p.created_at} /> against <code>{p.repo}</code> at{" "}
                <code>{p.base_sha.slice(0, 7)}</code>. Not tested yet. The pull request may be public, so check
                the diff for customer details first.
              </p>
              <button
                className="btn-primary"
                disabled={busy}
                onClick={() => act(`${url}/${encodeURIComponent(p.id)}/pull-request`)}
              >
                {busy ? "Opening…" : "Open draft pull request"}
              </button>
            </>
          )}
        </>
      )}
      {ready && !working && (!p || again || closed) && (
        <div className="space-y-2">
          <p className="iexplain">
            Sends this issue’s traces and the source files it reads from{" "}
            <code>
              {fix.repository!.repo}
              {fix.repository!.path && `/${fix.repository!.path}`}
            </code>{" "}
            to your model provider through OpenRouter. Nothing is written to GitHub until you have reviewed the
            diff.
          </p>
          {ask}
        </div>
      )}
    </section>
  );
}
