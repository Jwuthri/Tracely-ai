"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import type { InboxItem } from "./AuditFindingsInbox";

type Assignment = { owner: string; stage: string };
type Detail = {
  assignment: Assignment;
  members: Record<string, string>;
  changes: string[] | null;
  evidence: { turn: number; id: string; quote: string; prompt: string; tools: string[] } | null;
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

function Evidence({ item }: { item: InboxItem }) {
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
  const { evidence, changes, verified, messages, assignment } = data;
  const changed = assignment.owner !== form.owner || assignment.stage !== form.stage;

  return <div className="space-y-4 text-fg-muted">
    <fieldset disabled={saving} className="flex min-w-0 flex-wrap items-end gap-3">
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
    </fieldset>
    {error && <p role="alert" className="text-fail">{error}</p>}
    <div className="grid min-w-0 gap-5 border-t border-line pt-4 md:grid-cols-2">
      <section className="min-w-0 space-y-2">
        <h4 className="font-medium text-fg">Contributing factors</h4>
        {evidence ? <>
          <p className="text-xs">First cited assistant reply · {evidence.id}{evidence.turn > 0 && " · Turn " + evidence.turn}</p>
          {evidence.prompt && <p>User · {evidence.prompt}</p>}
          <blockquote className="border-l-2 border-warn pl-3 text-fg">{evidence.quote}</blockquote>
          {!!evidence.tools.length && <p>Tools requested by this point · {evidence.tools.join(", ")}</p>}
        </> : <p>No assistant citation available on the final text branch.</p>}
        <p className="text-xs">{changes === null ? "No earlier measurement for comparison."
          : changes.length ? "Changed since the previous measurement · " + changes.join(", ")
          : "No tracked configuration changes since the previous measurement."}</p>
        <p className="text-xs">Review these clues before attributing a cause.</p>
      </section>
      <section className="min-w-0 space-y-2">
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
    </div>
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
      {demo ? <p className="text-fg-muted">Sample evidence · {item.evidence}</p> : <Evidence key={item.id} item={item} />}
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
