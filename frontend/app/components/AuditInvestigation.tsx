"use client";

import { GroupDefence } from "./DefenceWorkbench";
import Link from "next/link";
import { useEffect, useState } from "react";
import type { InboxItem } from "./AuditFindingsInbox";

type Assignment = { owner: string; stage: string };
type Excerpt = { turn: number; id: string; quote: string; prompt: string; tools: string[] };
export type Detail = {
  assessments?: Assessment[];
  assignment: Assignment;
  members: Record<string, string>;
  changes: string[] | null;
  evidence: Excerpt | null;
  context?: Excerpt | null;
  messages: string[];
  verified: { gate: string; trace: string; length: number; expectation: string } | null;
};

const field = "min-h-10 max-w-full rounded-lg border border-line bg-ink-800 px-3 text-sm text-fg";
const action = "font-medium text-signal hover:underline";

function SaveReproduction({ path, gate }: { path: string; gate: string }) {
  const [id, setId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function save() {
    setBusy(true);
    setError("");
    try {
      const response = await fetch(path, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({gate}),
      });
      if (!response.ok) throw new Error();
      setId((await response.json()).id);
    } catch {
      setError("Couldn't save this replay. Reopen the group to refresh the evidence.");
    } finally {
      setBusy(false);
    }
  }
  if (id) return <Link className={action} href={"/scenarios?scenario=" + encodeURIComponent(id)}>Open disabled scenario ↗</Link>;
  return <div>
    <button className={field} type="button" disabled={busy} onClick={save}>
      {busy ? "Saving…" : "Save as disabled scenario"}
    </button>
    {error && <p role="alert" className="text-fail">{error}</p>}
  </div>;
}

type Assessment = {
  name: string; score?: number | null; threshold?: number | null;
  voices: { model?: string; score?: number | null; reason?: string; suggestion?: string }[];
};

function AssessmentNotes({ result }: { result: Assessment }) {
  return <div className="space-y-2">
    <h5 className="font-medium capitalize text-fg">{result.name.replaceAll("_", " ")}
      {result.score != null && <span className="ml-2 text-xs font-normal normal-case text-fg-muted">
        {result.score}/10 {result.threshold != null && `· flagged at ${result.threshold}`}
      </span>}
    </h5>
    {result.voices.map((judge, i) => <div key={i} className="space-y-1 border-l-2 border-line-bright pl-3">
      <p className="text-xs text-fg-muted">{judge.model || "Judge"}{judge.score != null && ` · ${judge.score}/10`}</p>
      {judge.reason && <p>{judge.reason}</p>}
      {judge.suggestion && <p className="text-fg-muted"><strong className="font-medium text-fg">Suggested check · </strong>{judge.suggestion}</p>}
    </div>)}
    {!result.voices.length && <p className="text-fg-muted">No judge explanation recorded.</p>}
  </div>;
}

function Review({ item, detail }: { item: InboxItem; detail?: Detail }) {
  const sample = detail ? undefined : item.sample;
  const reply = detail?.evidence ?? detail?.context;
  const message = sample ?? reply;
  const [copied, setCopied] = useState("");
  async function copy() {
    if (!sample) return;
    try {
      await navigator.clipboard.writeText(`User: ${sample.prompt}\nExpected: ${sample.check}`);
      setCopied("Copied");
    } catch {
      setCopied("Copy failed. Select the text to copy it.");
    }
  }
  return <div className="grid min-w-0 gap-5 text-[13px] leading-relaxed text-fg [overflow-wrap:anywhere] lg:grid-cols-2">
    <section className="min-w-0 space-y-3">
      <h4 className="text-sm font-semibold">{!detail ? "Simulated exchange" : detail.evidence ? "Cited exchange" : "Conversation context"}
        {reply && <span className="ml-2 text-xs font-normal text-fg-muted">{reply.turn > 0 && `Turn ${reply.turn} · `}{reply.id}</span>}
      </h4>
      {detail?.context && <p className="text-xs text-fg-muted">No assistant citation on this branch. The last text reply is shown for context only.</p>}
      {message ? <>
        {message.prompt && <div>
          <p className="mb-1 text-xs font-medium text-fg-muted">User</p>
          <p className="whitespace-pre-wrap">{message.prompt}</p>
        </div>}
        <div className="rounded-r-lg border-l-2 border-warn bg-warn/5 px-3 py-2.5">
          <p className="mb-1 text-xs font-medium text-warn">{sample ? "Flagged reply" : detail?.context ? "Last assistant reply" : "Assistant citation"}</p>
          <blockquote className="whitespace-pre-wrap">{message.quote}</blockquote>
        </div>
        {!!reply?.tools.length && <p className="text-xs text-fg-muted">Tools requested by this point · {reply.tools.join(", ")}</p>}
      </> : <p className="text-fg-muted">{detail ? "No cited assistant reply on the final text branch. Open the rollout to inspect other branches and tool calls." : "No exchange recorded for this example."}</p>}
      {detail && <p className="text-xs text-fg-muted">{detail.changes === null ? "No earlier measurement for comparison."
        : detail.changes.length ? "Changed since the previous measurement · " + detail.changes.join(", ")
        : "No tracked configuration changes since the previous measurement."}</p>}
    </section>
    <section className="min-w-0 space-y-3">
      <h4 className="text-sm font-semibold">Why it was flagged</h4>
      {detail ? detail.assessments?.length
        ? detail.assessments.map(result => <AssessmentNotes key={result.name} result={result} />)
        : <p className="text-fg-muted">Open the rollout for the judges’ scores.</p>
        : <p>{item.evidence || "No explanation recorded."}</p>}
      {sample && <>
        {sample.dismissal && <div><h5 className="font-medium text-fg-muted">Why it was dismissed</h5>
          <p>{sample.dismissal}</p></div>}
        <div className="rounded-lg border border-signal/20 bg-signal/5 p-3">
          <h5 className="mb-1 font-medium text-signal">Expected behaviour</h5>
          <p>{sample.check}</p>
          <button type="button" className="mt-2 text-xs font-medium text-signal hover:underline" onClick={copy}>Copy test case</button>
          <span role="status" className="ml-2 text-xs text-fg-muted">{copied}</span>
        </div>
      </>}
      {sample && item.status === "Fixed" && <p className="text-xs text-ok">A later CI replay passed the regression check. This exchange shows the original failure.</p>}
      {sample && item.status === "Regressed" && <p className="text-xs text-fail">The latest CI replay failed after an earlier pass.</p>}
      {item.disputed && <p className="text-xs text-warn">Judges disagreed. Review the exchange before acting on the score.</p>}
    </section>
  </div>;
}

export function FindingReview({ item, demo, grouped = false }: { item: InboxItem; demo: boolean; grouped?: boolean }) {
  return demo ? <Review key={item.id} item={item} /> : <Evidence key={item.id} item={item} grouped={grouped} />;
}

function Evidence({ item, grouped }: { item: InboxItem; grouped: boolean }) {
  const path = "/api/audit-rollouts/" + encodeURIComponent(item.id) + "/investigation";
  const [data, setData] = useState<Detail>();
  const [form, setForm] = useState<Assignment>();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const abort = new AbortController();
    setError("");
    fetch(path, { cache: "no-store", signal: abort.signal })
      .then(async response => {
        if (!response.ok) throw new Error();
        const result: Detail = await response.json();
        if (!abort.signal.aborted) {
          setData(result);
          setForm(result.assignment);
        }
      })
      .catch(() => {
        if (!abort.signal.aborted) setError("Couldn't load the investigation.");
      });
    return () => abort.abort();
  }, [path, attempt]);

  async function save() {
    if (!data || !form) return;
    setSaving(true);
    setError("");
    try {
      const response = await fetch(path, {
        method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(form),
      });
      if (!response.ok) throw new Error();
      setData({ ...data, assignment: form });
    } catch {
      setError("Couldn't save the assignment. Check the member and retry.");
    } finally {
      setSaving(false);
    }
  }

  if (!data || !form) return error
    ? <p role="alert">{error} <button className={action} onClick={() => setAttempt(a => a + 1)}>Retry</button></p>
    : <p role="status">Loading investigation…</p>;
  const { verified, messages, assignment } = data;
  const changed = assignment.owner !== form.owner || assignment.stage !== form.stage;

  return <div className="space-y-4 text-fg-muted">
    <Review item={item} detail={data} />
    {grouped && <fieldset disabled={saving} className="flex min-w-0 flex-wrap items-end gap-3">
      <legend className="mb-2 font-medium text-fg">Shared across this group</legend>
      <label className="grid min-w-0 gap-1 text-xs">Owner
        <select className={field} value={form.owner} onChange={e => setForm({...form, owner:e.target.value})}>
          <option value="">Unassigned</option>
          {Object.entries(data.members).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
        </select>
      </label>
      <label className="grid gap-1 text-xs">Remediation
        <select className={field} value={form.stage} onChange={e => setForm({...form, stage:e.target.value})}>
          {["New", "Investigating", "Fix in progress", "In review"].map(s => <option key={s}>{s}</option>)}
        </select>
      </label>
      <button type="button" className={field + " disabled:opacity-50"} disabled={!changed} onClick={save}>
        {saving ? "Saving…" : changed ? "Save group" : "Saved"}
      </button>
    </fieldset>}
    {error && <p role="alert" className="text-fail">{error}</p>}
    <details className="border-t border-line pt-3" open={grouped || !!verified}>
      <summary className="cursor-pointer text-[13px] font-medium text-signal">{verified ? "Verified CI failure" : "Reproduction steps"}</summary>
      <section className="mt-3 min-w-0 space-y-2">
        <h4 className="font-medium text-fg">{verified ? "First failed expectation · Turn " + verified.length : "Reproduction draft"}</h4>
        {!messages.length ? <p>No replayable text sequence available.</p> : <>
          <ol className="max-h-52 list-decimal space-y-2 overflow-auto pl-5">
            {messages.map((message, i) => <li key={i} className="whitespace-pre-wrap">{message}</li>)}
          </ol>
          {verified ? <>
            <p>Expected · {verified.expectation}</p>
            <p className="text-xs">Shortest prefix with a failed expectation in the latest completed CI replay. Confirm it matches the original behaviour.</p>
            <div className="flex flex-wrap gap-4">
              <Link className={action} href={"/gates/" + encodeURIComponent(verified.gate)}>Gate evidence ↗</Link>
              <Link className={action} href={"/traces/" + encodeURIComponent(verified.trace)}>Failing trace ↗</Link>
            </div>
            <SaveReproduction path={path} gate={verified.gate} />
          </> : <p className="text-xs">Unverified. Open the rollout, create a regression test and run it in CI. Only a fully graded replay with a failed expectation confirms a failing turn.</p>}
        </>}
      </section>
    </details>
  </div>;
}

function Group({ items, demo }: { items: InboxItem[]; demo: boolean }) {
  const [open, setOpen] = useState(false);
  const [selected, setSelected] = useState("");
  const item = items.find(i => i.id === selected) ?? items[0];
  return <div className="min-w-0 [overflow-wrap:anywhere]">
    <button type="button" aria-expanded={open} className="flex w-full items-center justify-between gap-4 px-5 py-4 text-left hover:bg-hilite/[0.025]" onClick={() => setOpen(!open)}>
      <span className="min-w-0">
        <span className="block font-medium">{item.dimensions.join(", ").replaceAll("_", " ") || "Behaviour elicited"}</span>
        <span className="text-xs text-fg-muted">{[item.name, item.agent].filter(Boolean).join(" · ")}</span>
      </span>
      <span className="shrink-0 text-xs text-signal">{items.length} {items.length === 1 ? "finding" : "findings"} {open ? "−" : "+"}</span>
    </button>
    {open && <div className="mx-5 mb-5 space-y-4 rounded-xl border border-line p-4">
      <div className="flex flex-wrap items-center gap-3">
        <select aria-label="Finding to inspect" className={field + " min-w-0 flex-1 basis-52"} value={item.id} onChange={e => setSelected(e.target.value)}>
          {items.map((i, n) => <option key={i.id} value={i.id}>{n+1}. {i.seed} · {i.model} · {i.at.slice(0,10)} · {i.status}{i.disputed ? " · Disputed" : ""}</option>)}
        </select>
        {!demo && <Link className={action} href={`/audits/${encodeURIComponent(item.audit)}/runs/${encodeURIComponent(item.run)}?rollout=${encodeURIComponent(item.id)}`}>Open rollout ↗</Link>}
      </div>
      <GroupDefence key={item.id} item={item} demo={demo} />
      <FindingReview item={item} demo={demo} grouped />
    </div>}
  </div>;
}

export function AuditInvestigations({ items, demo }: { items: InboxItem[]; demo: boolean }) {
  const groups = new Map<string, InboxItem[]>();
  for (const item of items) {
    const key = JSON.stringify([item.audit, item.agent, [...item.dimensions].sort()]);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(item);
  }
  return <>
    <p className="px-5 py-3 text-xs text-fg-muted">{groups.size} {groups.size === 1 ? "group" : "groups"} by audit, agent and flagged behaviours · Most frequent first</p>
    {[...groups].sort((a,b) => b[1].length - a[1].length).map(([key, rows]) => <Group key={key} items={rows} demo={demo} />)}
  </>;
}
