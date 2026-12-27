import Link from "next/link";
import { unstable_rethrow } from "next/navigation";
import { getJson, getTrace, type TraceDetailData, type EvalScore, type SpanOut } from "@/app/lib/api";
import { dur } from "@/app/components/ops-format";
import { fmtUsd } from "@/app/lib/usage";
import { gradeLabels } from "@/app/lib/tracesView";

const trace = (id: string) => "/traces/" + encodeURIComponent(id);
export const compareUrl = (left: string, right: string) =>
  trace(left) + "?" + new URLSearchParams({ compare: right });

export function parseTraceId(value: string) {
  const text = value.trim();
  // A pasted URL is only a source for the ID. Never fetch it.
  const match = text.match(/^(?:https?:\/\/[^/]+)?\/traces\/([^/?#]+)\/?(?:[?#].*)?$/i);
  let id = text;
  if (match) {
    try { id = decodeURIComponent(match[1]); } catch { return ""; }
  }
  return /^[\w:.-]{1,128}$/.test(id) && id !== "." && id !== ".." ? id : "";
}

function stats(data: TraceDetailData) {
  const spans = data.spans;
  const start = spans.reduce((n, s) => Math.min(n, Date.parse(s.start_time)), Infinity);
  const end = spans.reduce((n, s) => Math.max(n, Date.parse(s.end_time || s.start_time)), 0);
  const billable = spans.filter(s => s.priced || s.cost > 0 || s.model_id || s.tokens);
  const unknown = billable.filter(s => !s.priced && !s.cost).length;
  const amount = billable.reduce((n, s) => n + s.cost, 0);
  const known = billable.length > unknown;
  const root = spans.find(s => !s.parent_span_id) ?? spans[0];
  const answer = [...spans].reverse().find(s => s.type === "GENERATION" && s.output);
  return {
    grade: gradeLabels[data.grade ?? "UNGRADED"],
    time: Number.isFinite(start) ? new Date(start).toISOString().slice(0,19).replace("T", " ") : "—",
    latency: Number.isFinite(end - start) ? dur(Math.max(0, end - start)) : "—",
    errors: String(spans.filter(s => s.level === "ERROR").length),
    tokens: spans.reduce((n, s) => n + s.tokens, 0).toLocaleString("en-US"),
    price: [known && (amount ? fmtUsd(amount) : "$0"), unknown && `${unknown} unpriced`].filter(Boolean).join(" · ") || "—",
    models: [...new Set(spans.map(s => s.model_id).filter(Boolean))].join(", ") || "—",
    input: root?.input || spans.find(s => s.input)?.input || "—",
    output: answer?.output || root?.output || "—",
  };
}

const fields = [
  ["time", "Started · UTC"], ["grade", "Evaluation"], ["errors", "Errors"], ["latency", "Duration"],
  ["tokens", "Tokens"], ["price", "Cost"], ["models", "Models"], ["input", "Request"], ["output", "Response"],
] as const;

function verdict(s: EvalScore) {
  const value = s.string_value || (s.value != null ? String(s.value) : "");
  return [s.verdict, value, s.evaluator_revision && "v" + s.evaluator_revision].filter(Boolean).join(" · ") || "—";
}

function grades(data: TraceDetailData) {
  const result = new Map<string, string[]>();
  for (const s of data.scores) {
    const key = s.name + " · " + s.evaluation_level.toLowerCase();
    const values = result.get(key) ?? [];
    values.push(verdict(s));
    result.set(key, values);
  }
  return result;
}

function step(s?: SpanOut) {
  if (!s) return "—";
  return [s.type, s.name, s.model_id, s.level === "ERROR" && (s.status_message || "Error")].filter(Boolean).join(" · ");
}

function Detail({ value }: { value: string }) {
  if (value.length < 360) return <span className="whitespace-pre-wrap">{value}</span>;
  return <details>
    <summary className="cursor-pointer text-signal">{value.slice(0, 180)}… Show full text</summary>
    <pre className="mt-2 max-h-80 overflow-auto whitespace-pre-wrap font-sans">{value}</pre>
  </details>;
}

function Difference({ name, a, b }: { name: string; a: string; b: string }) {
  const changed = a !== b && name !== "Started · UTC";
  return <div className="grid grid-cols-2 gap-x-5 gap-y-1 border-t border-line px-4 py-3 md:grid-cols-[9rem_1fr_1fr] sm:px-6">
    <div className="col-span-2 text-xs text-fg-muted md:col-span-1">{name}</div>
    <div><Detail value={a} /></div>
    <div className={changed ? "border-l-2 border-signal pl-2" : ""}><Detail value={b} /></div>
  </div>;
}

export function Comparison({ left, right }: { left: TraceDetailData; right: TraceDetailData }) {
  const a = stats(left), b = stats(right);
  const first = grades(left), second = grades(right);
  const names = [...new Set([...first.keys(), ...second.keys()])];
  const count = Math.max(left.spans.length, right.spans.length);
  const steps = Array.from({ length: count }, (_, i) =>
    ({ a: step(left.spans[i]), b: step(right.spans[i]) }));
  const change = steps.findIndex(row => row.a !== row.b);
  return <section aria-label="Trace comparison" className="card min-w-0 text-[13px] leading-5 [overflow-wrap:anywhere]">
    <header className="grid grid-cols-2 gap-x-5 gap-y-2 px-4 py-4 sm:px-6 md:grid-cols-[9rem_1fr_1fr]">
      <Link className="col-span-2 text-signal hover:underline md:col-span-1" href={compareUrl(right.trace_id, left.trace_id)}>Swap sides ⇄</Link>
      {[left, right].map((t, i) => <Link key={t.trace_id} href={trace(t.trace_id)} className="min-w-0 hover:text-signal">
        <strong>{i ? "B" : "A"} · {t.spans[0]?.name || "Trace"} ↗</strong>
        <span className="block font-mono text-xs text-fg-muted">{t.trace_id}</span>
      </Link>)}
    </header>
    {fields.map(([key, name]) => <Difference key={key} name={name} a={a[key]} b={b[key]} />)}
    {names.length > 0 && <details className="border-t border-line">
      <summary className="cursor-pointer px-4 py-3 font-semibold sm:px-6">Evaluator results · {names.length}</summary>
      {names.map(name => <Difference key={name} name={name}
        a={first.get(name)?.join("\n") ?? "—"} b={second.get(name)?.join("\n") ?? "—"} />)}
    </details>}
    <details className="border-t border-line">
      <summary className="cursor-pointer px-4 py-3 font-semibold sm:px-6">Execution order · {change < 0
        ? "Same calls, models and error states" : "First difference at step " + (change + 1)}</summary>
      {steps.map(({a,b}, i) => <Difference key={i} name={"Step " + (i + 1)} a={a} b={b} />)}
    </details>
  </section>;
}

type Recent = { trace_id: string; root_name: string; ts: string };

export async function CompareTraces({ left, target }: { left: TraceDetailData; target: string }) {
  const id = parseTraceId(target);
  let right: TraceDetailData | null = null;
  let recent: Recent[] = [];
  let error = "";
  try {
    if (target && (!id || left.trace_id === id)) error = "Choose a different trace ID or trace link.";
    if (id && !error) {
      right = await getTrace(id);
      if (!right.spans.length) error = "That trace isn’t available in this workspace.";
    }
    if (!right || error) {
      const items = await getJson<Recent[]>("/api/traces?limit=13");
      recent = items.filter(x => x.trace_id !== left.trace_id).slice(0,12);
    }
  } catch (e) {
    unstable_rethrow(e);
    error = "Couldn’t load comparison data. Please try again.";
  }
  return <div className="space-y-5">
    <Link href={trace(left.trace_id)} className="text-sm text-fg-muted hover:text-signal">← Back to trace</Link>
    <h1 className="font-display text-2xl font-bold">Compare traces</h1>
    <form method="get" action={trace(left.trace_id)} className="flex flex-wrap items-end gap-3">
      <label className="min-w-0 grow text-xs text-fg-muted">Compare with
        <input name="compare" defaultValue={id} key={id} required placeholder="Paste a trace ID or link" className="input mt-1 w-full" />
      </label>
      <button className="btn-primary" type="submit">Compare</button>
    </form>
    {error && <p role="alert" className="text-sm text-warn">{error}</p>}
    {right && !error ? <Comparison left={left} right={right} /> :
      <section className="card text-[13px]">
        <h2 className="px-5 py-4 font-semibold">Recent traces</h2>
        {recent.map(item => <Link key={item.trace_id} href={compareUrl(left.trace_id, item.trace_id)}
          className="flex flex-wrap items-center justify-between gap-2 border-t border-line px-5 py-3 transition-colors hover:bg-ink-700">
          <span className="min-w-0 break-all">{item.root_name || "Trace"} · {item.trace_id}</span>
          <span className="text-xs text-fg-muted">{item.ts.slice(0,19).replace("T", " ")} UTC</span>
        </Link>)}
        {!recent.length && !error && <p className="px-5 pb-4 text-fg-muted">No other recent traces available.</p>}
      </section>}
  </div>;
}
