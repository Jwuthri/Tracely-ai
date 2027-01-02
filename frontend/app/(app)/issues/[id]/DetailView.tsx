"use client";
import { WatchLink } from "@/app/components/WatchLink";
import { useState } from "react";
import { useRouter } from "next/navigation";
import type { Detail, Fix } from "../types";
import { FixPanel } from "./FixPanel";
import { TimeAgo } from "@/app/components/TimeAgo";

const trace = (id: string) => "/traces/" + encodeURIComponent(id);
const stamp = (s: string) => s.slice(0, 16).replace("T", " ") + " UTC";
function Comparison({ issue: c }: { issue: Detail }) {
  const cmp = c.comparison;
  if (!cmp) return <p className="ipanel">No retained spans available for comparison.</p>;
  const { failure, success, failing, passing, difference } = cmp;
  const member = c.members.find((m) => m.trace_id === failure);
  return (
    <section className="ipanel">
      <div className="ibar">
        <h2>Execution comparison</h2>
        <span className="itag">{cmp.env}</span>
      </div>
      <p className="iexplain mb-4">
        {!success
          ? "No graded, error-free pass for this agent and environment."
          : difference === null
          ? "The recorded steps match. Check the output and evaluator verdicts."
          : `First difference at step ${
              difference + 1
            }. Baseline chosen by input overlap among recent passes.`}
      </p>
      <div className="ipair">
        <a href={trace(failure)} className="text-fail">
          Failing trace ↗
        </a>
        {success ? (
          <a href={trace(success)} className="text-ok">
            Passing trace ↗
          </a>
        ) : (
          <span>No baseline</span>
        )}
      </div>
      {Array.from({ length: Math.max(failing.length, passing.length) }, (_, i) => (
        <div key={i} className={`ipair istep ${i === difference ? "idiff" : ""}`}>
          {[failing[i], passing[i]].map((step, col) => (
            <div key={col} className="min-w-0">
              <span className="mr-2 text-fg-muted">{i + 1}</span>
              {step?.name || "—"}
              {step?.model && <small className="ml-1 text-fg-muted">{step.model}</small>}
              {step?.error && <div className="text-fail">{step.message || "Error"}</div>}
            </div>
          ))}
        </div>
      ))}
      {member && (
        <div className="mt-4 space-y-2 text-xs text-fg-muted">
          {member.input && <p className="line-clamp-3">{member.input}</p>}
          {member.failed?.map((f, i) => (
            <p key={i}>
              <strong className="text-fg">{f.name}</strong> · {f.reason || "Failed"}
            </p>
          ))}
          {member.evidence && (
            <details>
              <summary>Why this trace matched</summary>
              <p>
                {member.evidence.match}{" "}
                {member.evidence.score != null && ` · ${Math.round(member.evidence.score * 100)}% similarity`}
              </p>
              <code>{member.evidence.signature}</code>
            </details>
          )}
        </div>
      )}
    </section>
  );
}

function draft(c: Detail, repository: string) {
  if (!/^[\w-]+\/[\w.-]+$/.test(repository) || /\/\.\.?$/.test(repository)) return "";
  const origin = typeof window === "undefined" ? "" : window.location.origin;
  const body = [
    `${c.count} occurrences · ${c.agent} · ${c.severity || "unrated"}`,
    `Investigation: ${origin}/issues/${c.id}`,
    c.comparison && `Failing trace: ${origin}${trace(c.comparison.failure)}`,
    c.comparison?.success && `Passing trace: ${origin}${trace(c.comparison.success)}`,
    c.versions?.introduced_in && `First affected version: ${c.versions.introduced_in}`,
    c.triage.confirmed && `Confirmed cause: ${c.triage.confirmed}`,
  ]
    .filter(Boolean)
    .join("\n");
  return `https://github.com/${repository}/issues/new?${new URLSearchParams({ title: c.label, body })}`;
}

export function DetailView({ issue: c, offset, fix }: { issue: Detail; offset: number; fix?: Fix | null }) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [selected, select] = useState<string[]>([]);
  const [target, choose] = useState("");
  const [repo, setRepo] = useState("");
  const [name, rename] = useState(c.label);
  const [cause, confirmCause] = useState(c.triage.confirmed || "");
  const [title, setTitle] = useState("");
  const active = ["OPEN", "PROMOTED"].includes(c.status);
  const hist = c.histogram || [];
  const peak = Math.max(1, ...hist.map((h) => h.count));
  const versions = c.versions?.rows || [];
  const url = draft(c, repo);
  const unique = new Set<string>();
  const pool = c.members.flatMap((m) => {
    const key = (m.input || m.summary || m.error || m.trace_id).trim().toLowerCase();
    if (unique.has(key) || c.coverage[m.trace_id]) return [];
    unique.add(key);
    return [{ id: m.trace_id, words: new Set((key + " " + (m.summary || "")).toLowerCase().split(/\W+/)) }];
  });
  // Start at the representative, then maximize distance from the nearest selection.
  const chosen: typeof pool = [];
  while (pool.length && chosen.length < 5) {
    const distance = (v: (typeof pool)[number]) =>
      Math.min(
        ...chosen.map(
          (w) =>
            1 - [...v.words].filter((t) => w.words.has(t)).length / new Set([...v.words, ...w.words]).size
        )
      );
    const best = pool.reduce((a, b) => (distance(a) >= distance(b) ? a : b));
    chosen.push(best);
    pool.splice(pool.indexOf(best), 1);
  }
  const variants = chosen.map((v) => v.id);
  const errorText = c.comparison?.failing.find((s) => s.error)?.message || c.members[0]?.summary || "";
  const check = /\b401\b|\b403\b/.test(errorText)
    ? "Verify the tool’s credentials and permissions in this environment. Replay one failing input before retrying the batch."
    : /\b429\b/.test(errorText)
    ? "Check the provider quota and retry delays. Replay a burst of requests with a bounded retry policy."
    : /timeout|timed out|\b504\b/i.test(errorText)
    ? "Compare the tool latency with its deadline. Check whether retries consume the remaining time budget."
    : "";
  async function change(action: string, value = "", traces: string[] = []) {
    if (
      action === "merge" &&
      !confirm("Move all occurrences and future matching failures into the selected issue?")
    )
      return;
    setBusy(true);
    setError("");
    try {
      const r = await fetch("/api/issues", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: c.id, action, value, traces }),
      });
      const result = await r.json();
      if (!r.ok)
        throw Error(typeof result.detail === "string" ? result.detail : "Could not update the issue.");
      select([]);
      if (result.id !== c.id) router.push("/issues/" + encodeURIComponent(result.id));
      else router.refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save changes.");
    } finally {
      setBusy(false);
    }
  }
  const targets = (
    <select aria-label="Destination issue" value={target} onChange={(e) => choose(e.target.value)}>
      <option value="">Destination issue</option>
      {c.targets.map((t) => (
        <option key={t.id} value={t.id}>
          {t.label}
        </option>
      ))}
    </select>
  );
  return (
    <>
      <header className="ibar gap-y-4">
        <div className="min-w-0 flex-1 basis-80">
          <div className="mb-2 flex flex-wrap items-center gap-2 text-xs text-fg-muted">
            <span className={`itag ${c.triage.regressed ? "regressed" : c.status.toLowerCase()}`}>
              {active ? (c.triage.regressed ? "Regressed" : "Open") : c.status.toLowerCase()}
            </span>
            <span className={`iseverity ${c.severity?.toLowerCase()}`}>{c.severity || "Unrated"}</span>
            {c.agent} · {c.taxonomy}
          </div>
          <div className="flex flex-wrap items-center gap-x-3"><h1 className="font-display text-2xl font-bold tracking-tight">{c.label}</h1><WatchLink /></div>
        </div>
        <div className="iactions">
          {active && (
            <button className="btn-ghost" disabled={busy} onClick={() => change("ignore")}>
              Ignore
            </button>
          )}
          <button
            disabled={busy}
            className="btn-primary"
            onClick={() => change(active ? "resolve" : "reopen")}
          >
            {active ? "Resolve" : "Reopen"}
          </button>
        </div>
      </header>
      {error && (
        <div role="alert" className="sticky top-3 z-20 rounded border border-fail bg-ink-900 p-3 text-fail">
          {error}
        </div>
      )}
      <section className="ipanel ibar">
        <div>
          <div className="text-xl font-semibold">{c.count} occurrences</div>
          <p className="text-xs text-fg-muted">
            First seen <TimeAgo ts={c.first_seen_at} /> · Last seen <TimeAgo ts={c.last_seen_at} />
          </p>
        </div>
        {hist.length > 0 && (
          <div className="min-w-0 flex-1 basis-64">
            <div className="ispark">
              {hist.map((h) => (
                <i
                  key={h.t}
                  title={`${stamp(h.t)} · ${h.count}`}
                  style={{ height: `${Math.max(4, (h.count * 100) / peak)}%`, opacity: h.count ? 1 : 0.15 }}
                />
              ))}
            </div>
            <div className="ibar mt-1 text-xs text-fg-muted">
              <span>{stamp(hist[0].t)}</span>
              <span>Peak {peak}</span>
              <span>{stamp(c.last_seen_at || hist.at(-1)!.t)}</span>
            </div>
          </div>
        )}
      </section>
      <div className="igrid">
        <div className="min-w-0 space-y-4">
          <Comparison issue={c} />
          <section className="ipanel space-y-3">
            <h2>
              {c.triage.confirmed
                ? "Confirmed cause"
                : c.description
                ? "Likely cause · AI analysis"
                : "Observed failure"}
            </h2>
            <p>
              {c.triage.confirmed ||
                c.description ||
                c.members.find((m) => m.trace_id === c.comparison?.failure)?.summary ||
                c.label}
            </p>
            {(c.proposed_fix || check) && (
              <>
                <h2>{c.proposed_fix ? "Proposed fix" : "What to check"}</h2>
                <p>{c.proposed_fix || check}</p>
              </>
            )}
            <details>
              <summary>{c.triage.confirmed ? "Edit confirmation" : "Record a confirmed cause"}</summary>
              <textarea
                aria-label="Confirmed cause"
                maxLength={256}
                value={cause}
                onChange={(e) => confirmCause(e.target.value)}
                placeholder="What did you verify?"
              />
              <div className="iactions">
                <button
                  className="btn-ghost"
                  disabled={!cause.trim() || busy}
                  onClick={() => change("confirm", cause)}
                >
                  Confirm cause
                </button>
                {c.triage.confirmed && (
                  <button className="ilink" disabled={busy} onClick={() => change("clear")}>
                    Clear
                  </button>
                )}
              </div>
            </details>
            <details>
              <summary>Grouping signature</summary>
              <code>{c.signature || "Legacy analysis"}</code>
            </details>
          </section>
          {fix && <FixPanel issue={c.id} initial={fix} />}
          <section className="ipanel" id="examples">
            <div className="ibar">
              <h2>Linked traces · {c.count}</h2>
              <button
                className="ilink"
                disabled={!variants.length && !selected.length}
                onClick={() => select(selected.length ? [] : variants)}
              >
                {selected.length ? "Clear selection" : `Select ${variants.length} varied inputs`}
              </button>
            </div>
            <p className="iexplain mb-3">
              Choose traces to capture as regression cases or correct the grouping. Identical inputs reuse a
              case.
            </p>
            {selected.length > 0 && (
              <div className="iactions my-3">
                <button className="btn-primary" disabled={busy} onClick={() => change("cover", "", selected)}>
                  {busy ? "Saving…" : `Add to regression suite (${selected.length})`}
                </button>
                <details className="w-full">
                  <summary>Move or split selection</summary>
                  <div className="iactions">
                    {targets}
                    <button
                      className="btn-ghost"
                      disabled={!target || busy}
                      onClick={() => change("move", target, selected)}
                    >
                      Move
                    </button>
                  </div>
                  <div className="iactions mt-2">
                    <input
                      placeholder="New issue title"
                      aria-label="New issue title"
                      maxLength={256}
                      value={title}
                      onChange={(e) => setTitle(e.target.value)}
                    />
                    <button
                      className="btn-ghost"
                      disabled={busy || !title.trim()}
                      onClick={() => change("split", title, selected)}
                    >
                      Split into issue
                    </button>
                  </div>
                </details>
              </div>
            )}
            {c.members.map((m) => (
              <div className="iexample" key={m.trace_id}>
                <input
                  type="checkbox"
                  aria-label={`Select ${m.trace_id}`}
                  checked={selected.includes(m.trace_id)}
                  onChange={(e) =>
                    select(
                      e.target.checked ? [...selected, m.trace_id] : selected.filter((t) => t !== m.trace_id)
                    )
                  }
                />
                <div className="min-w-0 flex-1">
                  <a href={trace(m.trace_id)} className="ititle line-clamp-2">
                    {m.input || m.error || m.trace_id} ↗
                  </a>
                  <p className="line-clamp-2">{m.summary || m.failed?.[0]?.reason || m.error}</p>
                  <div className="mt-1 flex flex-wrap gap-2 text-xs">
                    {m.is_medoid && <span className="text-signal">Representative</span>}
                    <TimeAgo ts={m.ts} />
                    {m.latency_ms != null && <span>{Math.round(m.latency_ms)} ms</span>}
                    {c.coverage[m.trace_id] && (
                      <a className="text-ok" href={`/cases/${c.coverage[m.trace_id]}`}>
                        Covered ↗
                      </a>
                    )}
                  </div>
                </div>
                <a className="ilink" href={`?offset=${offset}&focus=${encodeURIComponent(m.trace_id)}`}>
                  {c.comparison?.failure === m.trace_id ? "Viewing" : "Compare"}
                </a>
              </div>
            ))}
            {!c.members.length && <p>These traces are no longer retained.</p>}
            <div className="iactions mt-3">
              {offset > 0 && (
                <a className="ilink" href={`?offset=${Math.max(0, offset - 25)}#examples`}>
                  Previous traces
                </a>
              )}
              {offset + 25 < c.count && (
                <a className="ilink" href={`?offset=${offset + 25}#examples`}>
                  Next traces →
                </a>
              )}
            </div>
          </section>
        </div>
        <aside className="min-w-0 space-y-4">
          <section className="ipanel space-y-3">
            <h2>Owner</h2>
            <select
              className="w-full"
              aria-label="Owner"
              disabled={busy || !Object.keys(c.owners).length}
              value={c.triage.owner || ""}
              onChange={(e) => change("assign", e.target.value)}
            >
              <option value="">Unassigned</option>
              {Object.entries(c.owners).map(([id, label]) => (
                <option key={id} value={id}>
                  {label}
                </option>
              ))}
            </select>
            {!Object.keys(c.owners).length && <p>No workspace members available.</p>}
            <details>
              <summary>Rename issue</summary>
              <input
                aria-label="Issue title"
                className="w-full"
                value={name}
                maxLength={256}
                onChange={(e) => rename(e.target.value)}
              />
              <button
                className="btn-ghost mt-2"
                disabled={busy || !name.trim()}
                onClick={() => change("rename", name)}
              >
                Save title
              </button>
            </details>
            <details>
              <summary>Merge into another issue</summary>
              {targets}
              <button
                className="btn-ghost mt-2"
                disabled={busy || !target}
                onClick={() => change("merge", target)}
              >
                Merge issue
              </button>
            </details>
            <details>
              <summary>Draft GitHub issue ↗</summary>
              <input
                className="w-full"
                aria-label="GitHub repository"
                value={repo}
                onChange={(e) => setRepo(e.target.value)}
                placeholder="owner/repository"
              />
              <p className="my-2">
                Opens GitHub with the title, counts, confirmed cause and trace links. Review before posting.
              </p>
              {url && (
                <a className="ilink" href={url} target="_blank" rel="noreferrer">
                  Review draft on GitHub ↗
                </a>
              )}
            </details>
          </section>
          <section className="ipanel space-y-3">
            <h2>Regression coverage</h2>
            <p>
              {c.cases.length} cases · {Object.keys(c.coverage).length} of {c.count} traces linked
            </p>
            {c.recurrence != null && (
              <p className={c.recurrence ? "text-fail" : "text-ok"}>
                {c.recurrence} production occurrences since resolution
              </p>
            )}
            {c.cases.map((k) => (
              <div key={k.id} className="border-t border-line pt-2">
                <a href={`/cases/${k.id}`} className="ititle">
                  {k.trace ? `Trace ${k.trace.slice(0, 16)}` : k.title} ↗
                </a>
                <div>
                  {k.status} ·{" "}
                  {k.gate ? (
                    <a className="ilink" href={`/gates/${k.gate}`}>
                      Latest CI · {k.verdict} ↗
                    </a>
                  ) : (
                    "No CI result"
                  )}
                </div>
              </div>
            ))}
            <a className="ilink inline-block" href="#examples">
              Choose examples ↓
            </a>
          </section>
          <section className="ipanel space-y-3">
            <h2>Release impact</h2>
            {c.versions?.introduced_in && (
              <p className="text-warn">First seen after clean releases in {c.versions.introduced_in}</p>
            )}
            {versions.some((v) => v.version) ? (
              versions.map((v, i) => (
                <div key={i}>
                  <div className="ibar text-xs">
                    <span>{v.version || "Unversioned"}</span>
                    <span>
                      {v.members} of {v.runs} runs
                    </span>
                  </div>
                  <div className="mt-1 h-1.5 rounded bg-ink-600">
                    <div
                      className="h-full rounded bg-fail"
                      style={{ width: `${(100 * v.members) / Math.max(v.runs, 1)}%` }}
                    />
                  </div>
                </div>
              ))
            ) : (
              <p>Send an agent version to compare releases.</p>
            )}
            {versions.length > 1 && (
              <a
                className="ilink inline-block"
                href={`/trends?view=compare&mode=versions&days=90&agent=${encodeURIComponent(
                  c.agent_id || ""
                )}`}
              >
                Compare versions →
              </a>
            )}
          </section>
          {!!c.triage.history?.length && (
            <section className="ipanel space-y-2">
              <h2>Activity</h2>
              {c.triage.history
                .slice(-10)
                .reverse()
                .map((h, i) => (
                  <p key={i} className="ibar">
                    {h.action}
                    <TimeAgo ts={h.at} />
                  </p>
                ))}
            </section>
          )}
        </aside>
      </div>
    </>
  );
}
