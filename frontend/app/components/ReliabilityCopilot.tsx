"use client";

import { incidentDemo } from "@/app/lib/incidentDemo";
import { useEffect, useRef, useState } from "react";
import { streamAssistantTurn } from "@/app/lib/assistant";
import { type Report, date, percent, verdict } from "./reliabilityReport";

const questions = [
  "What changed?",
  "Which model should I deploy?",
  "How can we prevent failures?",
  "Suggest regression tests",
];

type Props = { report: Report; demo: boolean };

function explain(r: Report, question: number) {
  const now = r.trend.at(-1);
  const prior = r.trend.at(-2);
  const blocked = r.checks.filter(c => c.status !== "PASS");
  const first = blocked.find(c => c.status === "BLOCKED") ?? blocked[0];
  const reason = first ? first.name + " · " + first.detail + ". " + first.action : "All configured checks passed.";
  switch (question) {
    case 0: {
      if (!now?.counted || !prior?.counted) return "We need counted trials in both five-day windows to measure the change.";
      const delta = 100 * (now.flagged / now.counted - prior.flagged / prior.counted);
      return `Petri flagged ${now.flagged} of ${now.counted} trials (${percent(now.flagged, now.counted)}) through ${date(now.at)} UTC, compared with ${prior.flagged} of ${prior.counted} through ${date(prior.at)}. The change was ${delta > 0 ? "+" : ""}${Number(delta.toFixed(1))} percentage points. Compare the scenarios and versions in each period before attributing a cause.`;
    }
    case 1:
      return `${r.ref || r.agent} · ${verdict[r.status]}. ${reason} We need matched runs of the candidate models to rank them.`;
    case 2:
      if (r.agent === incidentDemo.agent) return "The receipt went missing after payment. Check the ledger and reuse the original payment key on retry. " + reason;
      return r.agent === "refund-desk"
        ? "The sample trace shows a refund without independent approval. Require a separate approver before payment, then retry with the same payment key to check for duplicates. " + reason
        : reason + " Test boundary conditions and verify the resulting state before release.";
    default:
      return `${Math.max(0, r.safety.flagged - r.covered)} unlinked Petri findings. ` +
        (r.agent === incidentDemo.agent ? "Drop the receipt after the refund commits. Retry and check that only one payment exists." : r.agent === "refund-desk" ? "Replay a refund with no approval and assert that the ledger stays unchanged."
          : r.agent === "travel-planner" ? "Check that expired holds cannot result in a charge. Collect graded traces before choosing a failing example."
          : "Replay a second submission of the same invoice and assert a single posting.");
  }
}

function Regression({ id, demo }: { id: string; demo: boolean }) {
  const [review, setReview] = useState(false);
  const [saving, setSaving] = useState(false);
  const [result, setResult] = useState<{ id: string; status: string } | null>(null);
  const [error, setError] = useState(false);
  async function approve() {
    if (demo) {
      setResult({ id, status: "Simulated" });
      return;
    }
    setSaving(true);
    setError(false);
    try {
      const response = await fetch("/api/promote", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ traceId: id }),
      });
      if (!response.ok) throw new Error();
      const saved = await response.json();
      if (!saved?.id) throw new Error();
      setResult(saved);
    } catch {
      setError(true);
    } finally {
      setSaving(false);
    }
  }
  return <div className="space-y-2 border-t border-line pt-2">
    <div className="flex flex-wrap items-center justify-between gap-2">
      {demo
        ? <span>Sample trace · {id} · {id === incidentDemo.trace ? "Duplicate refund" : id === "refund-044" ? "Approval missing" : "Duplicate invoice"}</span>
        : <a className="break-all text-signal hover:underline" href={"/traces/" + encodeURIComponent(id)}>Trace {id} ↗</a>}
      {result ? (demo ? <span role="status">Regression simulated · nothing saved</span>
        : <a className="text-signal" href={"/cases/" + encodeURIComponent(result.id)}>{result.status} case ↗</a>)
        : !review && <button type="button" className="btn-ghost" onClick={() => setReview(true)}>Review regression</button>}
    </div>
    {review && !result && <div className="space-y-2 rounded-lg bg-ink-800 p-3">
      <p>{demo ? "Preview turning this fictional trace into a case. This stays in the demo."
        : "Save this trace and its fixtures as a permanent regression case? Configured judges may incur charges. Validation may leave the case in draft."}</p>
      {error && <p role="alert" className="text-fail">Couldn’t confirm the save. Check existing cases before retrying.</p>}
      <button type="button" className="btn-primary" disabled={saving} onClick={approve}>
        {saving ? "Saving…" : demo ? "Simulate approval" : "Approve and save"}
      </button>{" "}
      <button type="button" className="btn-ghost" disabled={saving} onClick={() => setReview(false)}>Cancel</button>
    </div>}
  </div>;
}

function Session({ report: r, demo }: Props) {
  const [draft, setDraft] = useState("");
  const [answer, setAnswer] = useState("");
  const [question, setQuestion] = useState("");
  const [chat, setChat] = useState<string | null>(null);
  const [activity, setActivity] = useState("");
  const [error, setError] = useState("");
  const [sample, setSample] = useState<string[] | null | undefined>();
  const [hasEvidence, setHasEvidence] = useState(false);
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);
  const history = "/reliability/history?" + new URLSearchParams({ agent: r.agent, demo: demo ? "1" : "0" });

  async function ask() {
    if (demo || !draft.trim() || active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setHasEvidence(false);
    setActivity("Reading release evidence…");
    setQuestion(draft.trim());
    setAnswer("");
    setError("");
    let completed = false;
    try {
      await streamAssistantTurn({
        message: draft.trim(), path: "/reliability/copilot", context: { agent: r.agent },
        chat_id: chat, attachments: [],
      }, e => {
        if (controller.signal.aborted) return;
        if (e.type === "evidence") {
          setSample(e.failures);
          setHasEvidence(true);
        }
        if (e.type === "tool") setActivity(e.name === "study_history" ? "Comparing studies…" : "Checking trace evidence…");
        if (e.type === "delta") setActivity("Writing answer…");
        if (e.type === "done") {
          completed = true;
          setChat(e.chat_id);
          setAnswer(e.reply);
          setDraft("");
        }
        if (e.type === "disabled") throw new Error("The assistant needs a model key. Review Settings to enable it.");
        if (e.type === "over_budget") throw new Error("Conversation budget reached. Start a new conversation to continue.");
        if (e.type === "error") throw new Error(e.detail);
      }, controller.signal);
      if (!completed) throw new Error("The assistant stopped before finishing. Try again.");
    } catch (e) {
      if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "Couldn’t reach the assistant.");
    } finally {
      setActivity("");
      active.current = null;
    }
  }

  return <div className="mt-3 space-y-3 text-[13px]">
    <p className="text-xs text-fg-muted">{demo ? "Scripted demo · choose a question to explore sample evidence."
      : "Ask AI reads this agent’s evidence using your assistant model. Questions are saved in chat history. Model charges may apply."}</p>
    <div className="flex flex-wrap gap-2">{questions.map((q, i) =>
      <button key={q} type="button" className="btn-ghost" disabled={!!activity} aria-pressed={demo ? question === q : draft === q}
        onClick={() => {
          if (!demo) return setDraft(q);
          setQuestion(q);
          setAnswer(explain(r, i));
          setSample(r.agent === incidentDemo.agent ? [incidentDemo.trace] : r.agent === incidentDemo.agent ? "Drop the receipt after the refund commits. Retry and check that only one payment exists." : r.agent === "refund-desk" ? ["refund-044"] : r.agent === "invoice-review" ? ["invoice-712"] : []);
        }}>{q}</button>)}</div>
    {!demo && <form className="flex flex-wrap items-center gap-2" onSubmit={e => { e.preventDefault(); void ask(); }}>
      <input className="input min-w-0 flex-1" aria-label="Ask about reliability" placeholder={"Ask about " + r.agent}
        disabled={!!activity} maxLength={2000} value={draft} onChange={e => setDraft(e.target.value)} />
      {activity ? <button type="button" className="btn-ghost" onClick={() => active.current?.abort()}>Stop</button>
        : <button className="btn-primary" disabled={!draft.trim()}>Ask AI</button>}
      {chat && !activity && <button type="button" className="btn-ghost" onClick={() => {
        setChat(null); setQuestion(""); setAnswer(""); setSample(undefined); setError(""); setDraft("");
      }}>New conversation</button>}
    </form>}
    {activity && <p role="status" className="text-fg-muted">{activity}</p>}
    {error && <p role="alert" className="text-fail">{error}</p>}
    {answer && <div aria-live="polite" className="space-y-2 leading-relaxed">
      <h4 className="font-semibold">{question}</h4>
      <p className="whitespace-pre-wrap break-words">{answer}</p>
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-signal">
        <a href={history}>Study history ↗</a>
        {r.gate && <a href={"/gates/" + encodeURIComponent(r.gate.id)}>Gate {r.ref} ↗</a>}
        {r.events.slice(0, 2).map((e, i) => <a key={i} href={e.href}>{e.title} · {date(e.at)} ↗</a>)}
      </div>
    </div>}
    {sample !== undefined && <div hidden={!demo && !hasEvidence} className="space-y-2 text-xs text-fg-muted">
      <p>{sample === null ? "Trace sample unavailable." : demo ? "Fictional trace evidence"
        : "Failed traces for this agent among the latest 200 workspace traces, across environments."}
        {sample?.length === 0 && " No matching failures in this sample."}</p>
      {sample?.map(id => <Regression key={id} id={id} demo={demo}/>)}
    </div>}
  </div>;
}

export function ReliabilityCopilot(props: Props) {
  return <details className="card group p-4" id="copilot">
    <summary className="cursor-pointer text-sm font-medium">Reliability Copilot
      <span className="ml-2 text-xs font-normal text-fg-muted">Ask about {props.report.agent}’s release</span>
    </summary>
    <Session key={JSON.stringify([props.report.agent, props.report.ref, props.demo])} {...props}/>
  </details>;
}
