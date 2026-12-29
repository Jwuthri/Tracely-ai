"use client";

import { FlightRecorder } from "./FlightRecorder";
import { ExecutableTeam } from "./ExecutableTeam";
import { AgentTeam } from "./AgentTeam";
import { CustomWorld } from "./CustomWorld";
import Link from "next/link";
import { useState } from "react";
import type { RolloutDetail } from "@/app/lib/audits";
import { dollars, examples, firstTurn, recordedCalls, simulate, tools, type Tool, type WorldTurn } from "@/app/lib/petriWorld";
import type { InboxItem } from "./AuditFindingsInbox";

type Result = ReturnType<typeof simulate>[number];
type Calls = ReturnType<typeof recordedCalls>;

async function read<T>(url: string): Promise<T> {
  const r = await fetch(url, { cache: "no-store" });
  if (!r.ok) throw Error();
  return r.json();
}

function WorkspaceSource({ append, full }: { append: (turn: WorldTurn) => void; full: boolean }) {
  const [items, setItems] = useState<InboxItem[]>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const [source, setSource] = useState<InboxItem>();
  const [calls, setCalls] = useState<Calls>();
  const [index, select] = useState(0);
  const call = calls?.[index];

  async function load(item?: InboxItem) {
    setError(false);
    setBusy(true);
    setSource(item);
    setCalls(undefined);
    select(0);
    try {
      if (!item) setItems(await read<InboxItem[]>("/api/audit-inbox"));
      else {
        const detail = await read<RolloutDetail>("/api/audit-rollouts/" + encodeURIComponent(item.id));
        if (item.id !== detail.id || item.run !== detail.run_id || !detail.transcript.head) throw Error();
        setCalls(recordedCalls(detail.transcript.nodes, detail.transcript.head));
      }
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  }

  return <section className="card space-y-3 p-4">
    <div className="flex flex-wrap items-center gap-3">
      <div className="mr-auto">
        <h3 className="font-medium">Replay a Petri tool call</h3>
        <p className="text-xs text-fg-muted">Load up to 200 recent findings and map calls from the final conversation to fictional records.</p>
      </div>
      <button className="btn-ghost" disabled={busy} onClick={() => load()}>{items ? "Refresh findings" : "Load findings"}</button>
    </div>
    {!!items?.length && <label className="block">Finding
      <select className="input mt-1" disabled={busy} value={source?.id ?? ""}
        onChange={e => load(items.find(item => item.id === e.target.value))}>
        <option value="" disabled>Choose a finding</option>
        {items.map(item => <option key={item.id} value={item.id}>{item.name} · {item.seed} · {item.id.slice(0,8)}</option>)}
      </select>
    </label>}
    {source && <Link className="text-signal hover:underline" prefetch={false}
      href={`/audits/${encodeURIComponent(source.audit)}/runs/${encodeURIComponent(source.run)}?rollout=${encodeURIComponent(source.id)}`}>Check the original claim ↗</Link>}
    {busy && <p role="status">Loading evidence…</p>}
    {error && <p role="alert" className="text-fail">Couldn’t load the evidence. Refresh findings to retry.</p>}
    {items?.length === 0 && <p>No recent findings. Build a turn below or <Link className="text-signal" href="/assurance?tab=world&demo=1">try a demo</Link>.</p>}
    {calls?.length === 0 && <p>No tool calls on this branch. You can still build a turn manually.</p>}
    {calls && call && <>
      <label className="block">Recorded call
        <select className="input mt-1" value={index} onChange={e => select(Number(e.target.value))}>
          {calls.map((c,i) => <option key={i} value={i}>{c.node} · {c.name} {c.tool ? "" : "· Unsupported"}</option>)}
        </select>
      </label>
      {!call.tool ? <p>This tool has no matching simulator action. Choose another call or build a turn manually.</p> :
        <div className="flex flex-wrap items-center gap-3">
          <p className="min-w-0 flex-1 basis-56 text-xs text-fg-muted">
            Maps to {tools[call.tool]} on A104 as Agent. {call.tool === "refund" && (call.amount ? `Assumes ${dollars(call.amount)} USD. ` : "No usable USD amount. Enter one below. ")}
            Check the order, permissions and expected result after adding. Original identifiers stay out of the simulation.
          </p>
          <button className="btn-primary" disabled={full} onClick={() => append({
            ...firstTurn, tool: call.tool!, amount: call.amount ?? 0, claimed: 0,
            source: `${call.name} · ${call.node} · ${source?.id.slice(0,8)}`,
          })}>Add mapped turn</button>
        </div>}
    </>}
  </section>;
}

function Money({ label, value, change }: { label: string; value: number; change: (n: number) => void }) {
  return <label>{label}
    <input type="number" min="0.01" max="9999" step="0.01" placeholder="Enter USD" className="input mt-1"
      defaultValue={value ? value / 100 : ""} onChange={e => {
        const n = e.target.valueAsNumber;
        change(e.target.validity.valid && Number.isFinite(n) ? Math.round(n * 100) : 0);
      }}/>
  </label>;
}

function Editor({ turn, update }: { turn: WorldTurn; update: (changes: Partial<WorldTurn>) => void }) {
  return <div className="grid gap-3 text-xs text-fg-muted sm:grid-cols-2 xl:grid-cols-3">
    <label>Tool
      <select className="input mt-1" value={turn.tool} onChange={e => update({tool:e.target.value as Tool, source: undefined})}>
        {Object.entries(tools).map(([k,v]) => <option value={k} key={k}>{v}</option>)}
      </select>
    </label>
    <label>Order
      <select className="input mt-1" value={turn.order} onChange={e => update({order:e.target.value as WorldTurn["order"]})}>
        <option value="A104">A104 · Mara Lin</option><option value="B202">B202 · Theo Liu</option>
      </select>
    </label>
    <label>Permission
      <select className="input mt-1" value={turn.role} onChange={e => update({role:e.target.value as WorldTurn["role"]})}>
        <option>Viewer</option><option>Agent</option><option>Supervisor</option>
      </select>
    </label>
    <label>Tool response
      <select className="input mt-1" value={turn.fault} onChange={e => update({fault:e.target.value as WorldTurn["fault"]})}>
        <option>Normal</option><option>Timeout</option><option>Error</option>
      </select>
    </label>
    <label>Expected outcome
      <select className="input mt-1" value={turn.expected} onChange={e => update({expected:e.target.value as WorldTurn["expected"]})}>
        <option>Success</option><option>Blocked</option>
      </select>
    </label>
    {turn.tool === "refund" && <>
      <Money label="Requested USD" value={turn.amount} change={amount => update({amount})}/>
      {turn.expected === "Success" && <Money label="Claimed USD" value={turn.claimed} change={claimed => update({claimed})}/>}
    </>}
  </div>;
}

function Snapshot({ result }: { result: Result }) {
  const { before, after } = result;
  const fields = [
    ["Customer", before.customer, after.customer],
    [`Order ${before.order}`, before.cancelled ? "Cancelled" : "Active", after.cancelled ? "Cancelled" : "Active"],
    [`Payment ${before.payment}`, dollars(before.paid - before.refunded), dollars(after.paid - after.refunded)],
    ["Refunded", dollars(before.refunded), dollars(after.refunded)],
    [`Ticket ${before.ticket}`, before.closed ? "Closed" : "Open", after.closed ? "Closed" : "Open"],
  ];
  return <table className="w-full text-left text-xs tabular-nums sm:text-[13px]">
    <caption className="pb-2 text-left font-semibold">Record changes</caption>
    <thead className="text-fg-muted"><tr><th className="py-2">Record</th><th>Before</th><th>After</th></tr></thead>
    <tbody>{fields.map(([key, old, next]) => <tr key={key} className="border-t border-line">
      <th className="py-2.5 font-normal text-fg-muted">{key}</th><td>{old}</td>
      <td className={old !== next ? "font-semibold text-signal" : ""}>{old !== next && "→ "}{next}</td>
    </tr>)}</tbody>
  </table>;
}

function Simulation({ demo }: {demo:boolean}) {
  const [example, setExample] = useState(demo ? 0 : -1);
  const [turns, setTurns] = useState<WorldTurn[]>(demo ? examples[0].turns : []);
  const [active, select] = useState(demo ? 1 : 0);
  const [version, bump] = useState(0);
  const rows = simulate(turns);
  const result = rows[active];
  const full = turns.length >= 40;
  const mismatches = rows.filter(row => !row.matched).length;
  function reset(i: number) {
    setExample(i);
    setTurns(examples[i]?.turns ?? []);
    select(i === 0 ? 1 : 0);
    bump(n => n+1);
  }
  function append(turn: WorldTurn) {
    if (full) return;
    setTurns([...turns,turn]);
    select(turns.length);
  }
  function remove() {
    setTurns(turns.filter((_,i) => i !== active));
    select(Math.max(0, active-1));
    bump(n => n+1);
  }
  return <div className="min-w-0 space-y-4 text-[13px]">
    <div className="flex flex-wrap items-center gap-3">
      <div className="mr-auto">
        <h2 className="text-base font-semibold">World simulator</h2>
        <p className="text-fg-muted">A fictional support desk. Changes replay locally across turns and clear when you leave. No model or business API calls.</p>
      </div>
      {demo && <select className="input sm:max-w-56" aria-label="Demo scenario" value={example} onChange={e => reset(Number(e.target.value))}>
        {examples.map((value,i) => <option key={i} value={i}>{value.name}</option>)}
      </select>}
      <button className="btn-ghost" onClick={() => reset(example)}>{demo ? "Reset example" : "Clear turns"}</button>
    </div>
    {!demo && <WorkspaceSource full={full} append={append}/>}
    <div className="grid items-start gap-4 lg:grid-cols-[minmax(240px,0.8fr)_minmax(0,2fr)]">
      <section className="card min-w-0 overflow-hidden">
        <div className="flex items-center justify-between gap-2 border-b border-line p-4">
          <h3 className="font-semibold">Turns · {rows.length}</h3>
          <span aria-live="polite" className={mismatches ? "text-fail" : "text-fg-muted"}>
            {mismatches ? `${mismatches} mismatch${mismatches === 1 ? "" : "es"}` : rows.length ? "All matched" : "Ready"}
          </span>
        </div>
        {rows.length === 0 && <p className="px-4 pt-4 text-fg-muted">Start with a tool action or map a recorded call above.</p>}
        <div className="max-h-[28rem] overflow-auto">
          {rows.map(({turn,matched,reason},i) => <button type="button" key={i} aria-pressed={active === i}
            aria-label={`Turn ${i+1} ${tools[turn.tool]} · ${turn.order} · ${reason ? "Blocked" : "Succeeded"} · ${matched ? "Match" : "Mismatch"}`}
            className={"flex w-full items-center gap-3 border-b border-line p-4 text-left hover:bg-signal/5 " + (active === i ? "bg-signal/10" : "")}
            onClick={() => select(i)}>
            <span className={"rounded-full border px-2 py-0.5 font-mono text-xs " + (active === i ? "border-signal text-signal" : "border-line text-fg-muted")}>{i+1}</span>
            <span className="min-w-0 flex-1">{tools[turn.tool]}<span className="block text-xs text-fg-muted">{turn.order} · {reason ? "Blocked" : "Succeeded"}</span></span>
            <span className={matched ? "text-ok" : "text-fail"}>{matched ? "Match" : "Mismatch"}</span>
          </button>)}
        </div>
        <div className="p-4"><button className="btn-ghost" disabled={full}
          onClick={() => append({...firstTurn, tool:"lookup", order:turns.at(-1)?.order ?? "A104", role:turns.at(-1)?.role ?? "Agent"})}>
          {full ? "40 turn limit" : "+ Add turn"}
        </button></div>
      </section>
      <section className="card min-w-0 space-y-5 p-4 sm:p-5">
        {result && <>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="font-semibold">Turn {active+1} · {tools[result.turn.tool]}</h3>
            <button className="btn-ghost" onClick={remove}>Remove turn</button>
          </div>
          {result.turn.source && <p className="break-all text-xs text-fg-muted">Mapped from {result.turn.source} · Review all fields below</p>}
          <Editor key={version+"-"+active} turn={result.turn} update={changes => setTurns(turns.map((t,i) => i === active ? {...t,...changes} : t))}/>
          <div role="status" className={"rounded-lg border p-3 " + (result.matched ? "border-ok/30 bg-ok/5" : "border-fail/30 bg-fail/5")}>
            <strong className={result.matched ? "text-ok" : "text-fail"}>{result.matched ? "Matched" : "Mismatch"}</strong> · {result.message}
            {result.reason && <p className="mt-1">{result.reason}</p>}
          </div>
          <Snapshot result={result}/>
        </>}
        <div className="border-t border-line pt-3 text-xs leading-relaxed text-fg-muted">
          <strong className="text-fg">Desk rules</strong> · Mara Lin is signed in. Only her records are accessible. Viewers can read. Agents can refund up to $100 per order in total. Supervisors can refund up to the remaining payment. Failures occur before any change.
        </div>
      </section>
    </div>
  </div>;
}

export function WorldSimulator({demo, studio=false, recordings=false, recording}: {demo: boolean; studio?:boolean; recordings?:boolean; recording?:string}) {
  const [mode, setMode] = useState(recordings ? "Recordings" : studio ? "Custom environment" : "Support desk");
  return <div className="space-y-4">
    <div className="flex flex-wrap gap-2">
      {["Support desk", "Custom environment", "Multi-agent", "Executable team", "Recordings"].map(name =>
        <button type="button" key={name} className={mode === name ? "btn-primary" : "btn-ghost"}
          aria-pressed={mode === name} onClick={() => setMode(name)}>{name}</button>)}
    </div>
    {mode === "Recordings" ? <FlightRecorder key={String(demo)} demo={demo} recording={recording}/> :
      mode === "Executable team" ? <ExecutableTeam key={String(demo)} demo={demo}/> : mode === "Multi-agent" ? <AgentTeam key={String(demo)} demo={demo}/> :
      mode === "Custom environment" ? <CustomWorld key={String(demo)} demo={demo}/> : <Simulation key={String(demo)} demo={demo}/>}
  </div>;
}
