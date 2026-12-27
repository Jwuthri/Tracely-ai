"use client";

import { useState } from "react";

type Fixture = { step: number; name: string; alias: string; input: unknown; output: unknown; error: boolean };
type Capture = {
  snapshot: string; version: string; model: string; prompt: string; request: string;
  answer: string; truncated: boolean; fixtures: Fixture[]; error: boolean;
};
type Quote = { calls: number; estimated_usd: number; confirmation: string };
type Trial = { steps: number[]; status: "answered" | "inconclusive"; answer: string };
const input = "mt-1 block w-full rounded-lg border border-line bg-ink-800 p-2 text-fg";

async function request<T>(path: string, body?: object): Promise<T> {
  const r = await fetch(path, {
    cache: "no-store", method: body ? "POST" : "GET", headers: { "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await r.json();
  if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Check the model ID, prompt and request.");
  return data;
}

function Workbench({ data, path, grade }: { data: Capture; path: string; grade: string }) {
  const [allowed, allow] = useState(data.fixtures.map(f => f.step));
  const [prompt, setPrompt] = useState("");
  const [query, setQuery] = useState("");
  const [model, setModel] = useState(data.model);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [quote, setQuote] = useState<Quote>();
  const [trial, setTrial] = useState<Trial>();
  const blocked = data.fixtures.find(f => !allowed.includes(f.step))?.step;
  const reachable = blocked === undefined ? data.fixtures.length : blocked - 1;

  function reset() {
    setQuote(undefined);
    setTrial(undefined);
    setError("");
  }

  async function compare() {
    if (busy) return;
    const body = { snapshot: data.snapshot, model, prompt, request: query, allowed };
    reset();
    setBusy(true);
    try {
      if (quote) setTrial(await request<Trial>(path, { ...body, confirmation: quote.confirmation }));
      else setQuote(await request<Quote>(path, body));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load comparison.");
    } finally { setBusy(false); }
  }

  return <div className="mt-4 space-y-4 border-t border-line pt-4 text-[13px] text-fg-muted [overflow-wrap:anywhere]">
    <div className="grid gap-3 sm:grid-cols-2">
      <div><h3 className="font-medium text-fg">Recorded · {grade}</h3>
        <p>{data.model || "No recorded model"} · {data.version || "Unversioned"} · {data.error ? "Execution error" : "No recorded errors"}</p>
        <p>{data.fixtures.length} tool calls</p>
      </div>
      <div aria-live="polite"><h3 className="font-medium text-fg">Permission replay · offline</h3>
        <p>{blocked ? `Stops at step ${blocked}. Later operations are unavailable.` : "All recorded steps allowed."}</p>
        <p>{reachable} of {data.fixtures.length} calls reachable</p>
      </div>
    </div>
    <p>Toggle access to recorded calls. Masked responses preserve basic structure and status. No real tools run.</p>
    <fieldset disabled={busy} className="space-y-2">
      {data.fixtures.map(f => <div key={f.step} className="rounded-lg bg-ink-800/60 px-3 py-2">
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={allowed.includes(f.step)} onChange={e => {
            reset();
            allow(e.currentTarget.checked ? [...allowed, f.step] : allowed.filter(i => i !== f.step));
          }} />
          <span className="flex-1">{f.step}. {f.name || "Unnamed tool"}</span>
          <span>{f.step === blocked ? "Blocked" : f.step > reachable ? "Unreachable" : f.error ? "Recorded error" : "Allowed"}</span>
        </label>
        <details className="mt-1 pl-5 text-xs">
          <summary className="cursor-pointer text-signal">Masked fixture · step_{f.step}_{f.alias}</summary>
          <pre className="mt-2 whitespace-pre-wrap">{JSON.stringify({ arguments: f.input, response: f.output }, null, 2)}</pre>
        </details>
      </div>)}
    </fieldset>
    <details>
      <summary className="cursor-pointer font-medium text-signal">Test a model or prompt</summary>
      <p className="mt-3">Compare a new reply with the recorded answer. Only the next permitted operation is offered at each step. This simulates one turn, without the agent’s memory or runtime.</p>
      <fieldset disabled={busy} className="mt-3 space-y-3">
        <label className="block">OpenRouter model ID
          <input className={input} maxLength={128} placeholder="provider/model" value={model}
            onChange={e => { reset(); setModel(e.target.value); }} />
        </label>
        <details>
          <summary className="cursor-pointer">Inspect recorded prompt and request</summary>
          <p className="mt-2 whitespace-pre-wrap">{data.prompt || "No recorded system prompt"}</p>
          <p className="mt-2 whitespace-pre-wrap">{data.request || "No recorded request"}</p>
          {data.truncated && <p className="text-warn">Some recorded text was shortened.</p>}
          <button type="button" onClick={() => { reset(); setPrompt(data.prompt); setQuery(data.request); }}
            className="btn-ghost mt-2">Copy recorded text into draft</button>
        </details>
        <div className="grid gap-3 sm:grid-cols-2">
          <label>Test system prompt<textarea rows={4} className={input} maxLength={6000} value={prompt}
            onChange={e => { reset(); setPrompt(e.target.value); }} /></label>
          <label>Test user request<textarea rows={4} className={input} maxLength={3000} value={query}
            onChange={e => { reset(); setQuery(e.target.value); }} /></label>
        </div>
        <p>Remove private data before confirming. OpenRouter receives the edited prompt, request, simulation instructions and reachable masked fixtures. The original trace stays unchanged.</p>
        {quote && <p role="status" className="text-warn">Up to {quote.calls} calls · estimated ${quote.estimated_usd.toFixed(4)} at full use. Actual charges may differ.</p>}
        <button type="button" disabled={!prompt.trim() || !query.trim() || !model.trim() || busy}
          className="btn-primary" onClick={compare}>
          {busy ? "Working…" : quote ? "Confirm paid simulation" : "Review estimated cost"}
        </button>
      </fieldset>
      {error && <p role="alert" className="mt-2 text-fail">{error}</p>}
      {trial && <div className="mt-4 grid gap-3 sm:grid-cols-2" aria-live="polite">
        <div><strong>Recorded · {grade}</strong><p className="whitespace-pre-wrap">{data.answer || "Unavailable"}</p></div>
        <div><strong>{trial.status === "answered" ? "Simulated · ungraded" : "Inconclusive"}</strong>
          <p>{trial.steps.length} of {data.fixtures.length} recorded calls replayed</p>
          <p className="whitespace-pre-wrap">{trial.answer || "The model response could not be replayed safely."}</p>
        </div>
      </div>}
    </details>
  </div>;
}

export function DigitalTwin({ traceId, grade }: { traceId: string; grade: string }) {
  const [data, setData] = useState<Capture>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const path = "/api/twins/" + encodeURIComponent(traceId);
  return <details className="card px-5 py-3" onToggle={async e => {
    if (!e.currentTarget.open || data || busy) return;
    setBusy(true);
    setError("");
    try { setData(await request<Capture>(path)); }
    catch (err) { setError(err instanceof Error ? err.message : "Could not capture this trace."); }
    finally { setBusy(false); }
  }}>
    <summary className="cursor-pointer text-sm font-medium">Digital twin · simulate this trace</summary>
    {busy && <p role="status">Preparing fixtures…</p>}
    {error && <p role="alert" className="mt-2 text-sm text-warn">{error}</p>}
    {data && <Workbench data={data} path={path} grade={grade} />}
  </details>;
}
