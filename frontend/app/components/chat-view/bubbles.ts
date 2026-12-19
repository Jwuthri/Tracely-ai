/* A turn's spans and scores → what the Conversation view draws: a user bubble, one line per
   tool call, an assistant bubble, and the verdict in plain words.

   Pure — no React, no fetching — because the mapping is where the odd cases live (a turn with
   no messages, tool calls and no reply, an image in a message, one of Tracely's own runs) and
   here each one is a unit test. It reads the same props the detailed view gets; nothing new is
   fetched. Provider shapes are the trace table's business (`trace-table/format.ts`). */

import type { EvalScore, FullTurn, SpanOut } from "../../lib/api";
import {
  classifyBlock,
  durationMs,
  fmtScoreValue,
  looksLikeMessage,
  messageList,
  msgRole,
  parseMaybe,
  selfMs,
  sortSpans,
} from "../trace-table/format";

// ── message content ──────────────────────────────────────────────────────────────

export type ChatPart =
  | { kind: "text"; text: string }
  | { kind: "image"; url: string; label: string }
  /** `url` is null when the block names audio the browser cannot be handed (no data, no URL). */
  | { kind: "audio"; url: string | null; label: string; transcript: string }
  | { kind: "file"; url: string | null; label: string }
  /** Structured data that is not prose: shown as formatted JSON, never as a bubble of braces. */
  | { kind: "data"; json: string };

type Obj = Record<string, unknown>;
const obj = (v: unknown): Obj => (v && typeof v === "object" && !Array.isArray(v) ? (v as Obj) : {});
const str = (v: unknown): string => (typeof v === "string" ? v : "");

// Blocks that are not something a person said: reasoning, and tool traffic — the tool lines
// carry that, one line each.
const NOT_SPEECH = new Set([
  "thinking", "redacted_thinking", "reasoning", "tool_use", "tool_result", "tool_call", "function_call",
]);

const ASSET_SHA = /^[0-9a-f]{64}$/;

/** Tracely's own media reference (`{asset: sha256, mime, name, text}`), which audit transcripts
 *  carry instead of bytes. Served by the asset proxy, which sniffs the type itself. */
function assetPart(o: Obj): ChatPart | null {
  const sha = str(o.asset);
  if (!ASSET_SHA.test(sha)) return null;
  const mime = str(o.mime);
  const family = str(o.kind) || mime.split("/")[0];
  const url = `/api/audit-assets/${sha}`;
  const label = str(o.name) || mime || "attachment";
  if (family === "image") return { kind: "image", url, label };
  if (family === "audio") return { kind: "audio", url, label, transcript: str(o.text) };
  return { kind: "file", url, label };
}

/** An audio block, across the spellings in use: OpenAI `input_audio: {data, format}`,
 *  `audio_url`, a base64 `source` with an `audio/*` media type, or a bare `{type: "audio"}`. */
function audioPart(o: Obj): ChatPart | null {
  const type = str(o.type).toLowerCase();
  const src = obj(o.source);
  const inner = obj(o.input_audio ?? o.audio ?? (typeof o.audio_url === "object" ? o.audio_url : null));
  const mime = str(src.media_type) || str(o.mime_type) || str(o.media_type) || str(inner.mime_type);
  if (!type.includes("audio") && !mime.startsWith("audio/") && !o.input_audio && !o.audio_url) return null;

  const link = str(o.audio_url) || str(inner.url) || str(o.url) || str(src.url);
  const data = str(inner.data) || str(src.data) || str(o.data);
  const format = str(inner.format) || str(o.format) || "wav";
  let url: string | null = null;
  if (/^(https?:\/\/|data:audio\/)/.test(link)) url = link;
  else if (data.startsWith("data:audio/")) url = data;
  else if (data.length > 16) url = `data:${mime || `audio/${format}`};base64,${data}`;
  return {
    kind: "audio",
    url,
    label: mime || `audio/${format}`,
    transcript: str(inner.transcript) || str(o.transcript) || str(o.text),
  };
}

function blockParts(block: unknown): ChatPart[] {
  if (typeof block === "string") return block.trim() ? [{ kind: "text", text: block }] : [];
  const o = obj(block);
  if (NOT_SPEECH.has(str(o.type).toLowerCase())) return [];
  const media = assetPart(o) ?? audioPart(o);
  if (media) return [media];
  const part = classifyBlock(block);
  if (part.kind === "text") return part.text.trim() ? [{ kind: "text", text: part.text }] : [];
  if (part.kind === "image") return part.url ? [{ kind: "image", url: part.url, label: part.label }] : [];
  if (part.kind === "file") return [{ kind: "file", url: part.url ?? null, label: part.label }];
  return [{ kind: "data", json: JSON.stringify(part.data, null, 2) }];
}

/** One message's content → the parts a bubble draws. Neighbouring text blocks become one. */
export function toParts(content: unknown): ChatPart[] {
  if (content == null || content === "") return [];
  if (typeof content === "string") {
    // A reply that is a JSON document (a structured output, a judge's verdict) reads as data.
    const parsed = parseMaybe(content);
    if (parsed && typeof parsed === "object") return [{ kind: "data", json: JSON.stringify(parsed, null, 2) }];
    return content.trim() ? [{ kind: "text", text: content }] : [];
  }
  if (typeof content !== "object") return [{ kind: "text", text: String(content) }];
  const parts = (Array.isArray(content) ? content : [content]).flatMap(blockParts);
  const merged: ChatPart[] = [];
  for (const p of parts) {
    const last = merged[merged.length - 1];
    if (p.kind === "text" && last?.kind === "text") last.text = `${last.text}\n${p.text}`;
    else merged.push(p.kind === "text" ? { ...p } : p);
  }
  return merged;
}

// ── one side of a turn ───────────────────────────────────────────────────────────

type Role = "user" | "assistant";
type Call = { id: string; name: string; args: string | null };
type Side = { content: unknown; calls: Call[] };

// @observe and the agent frameworks record a run's arguments and return value as {name: value}.
// Under one of these names the value IS the message (or holds it).
const PROMPT_KEYS = ["prompt", "input", "question", "query", "user_input", "msg", "message", "text", "content"];
const REPLY_KEYS = ["output", "answer", "response", "result", "reply", "final_output", "text", "content", "message"];

function payload(v: unknown): string | null {
  if (v == null || v === "") return null;
  return typeof v === "string" ? v : JSON.stringify(v);
}

/** The tools a message asks for: OpenAI `tool_calls`, or Anthropic `tool_use` content blocks. */
function callsOf(toolCalls: unknown, content: unknown): Call[] {
  const out: Call[] = [];
  for (const raw of Array.isArray(toolCalls) ? toolCalls : []) {
    const c = obj(raw);
    const fn = obj(c.function ?? c);
    out.push({
      id: str(c.id),
      name: str(fn.name) || str(c.name) || "tool",
      args: payload(fn.arguments ?? c.arguments ?? c.args ?? c.input),
    });
  }
  for (const raw of Array.isArray(content) ? content : []) {
    const b = obj(raw);
    if (b.type === "tool_use") out.push({ id: str(b.id), name: str(b.name) || "tool", args: payload(b.input) });
  }
  return out;
}

function fromMessage(m: Obj): Side {
  const kwargs = obj(m.kwargs); // LangChain's serialized message form
  const content = m.content ?? kwargs.content;
  return { content, calls: callsOf(m.tool_calls ?? kwargs.tool_calls, content) };
}

/** What `role` said in a turn's input or output. A payload is often the agent's whole state —
 *  every message so far — so this is that side's LAST message. `null` = this side said nothing. */
export function readSide(raw: string | null, role: Role): Side | null {
  if (raw == null || raw.trim() === "") return null;
  return sideOf(parseMaybe(raw), role, 0);
}

function sideOf(value: unknown, role: Role, depth: number): Side | null {
  if (typeof value === "string") return { content: value, calls: [] };
  const list = messageList(value);
  if (list) {
    let found: Obj | undefined;
    for (const m of list) if (msgRole(m) === role) found = m;
    return found ? fromMessage(found) : null;
  }
  if (looksLikeMessage(value)) return fromMessage(value);
  const o = obj(value);
  if (Array.isArray(o.content)) return { content: o.content, calls: [] }; // {content: [blocks]}
  for (const key of role === "user" ? PROMPT_KEYS : REPLY_KEYS) {
    const inner = o[key];
    if (typeof inner === "string" && inner.trim()) return { content: inner, calls: [] };
    // {output: {role, content}} or {output: [messages]} — but {input: {order_id: …}} is data.
    if (inner && typeof inner === "object" && depth < 2) {
      const side = sideOf(inner, role, depth + 1);
      if (side && (side.calls.length > 0 || typeof side.content === "string" || Array.isArray(side.content))) return side;
    }
  }
  return { content: value, calls: [] }; // content blocks, or data
}

// ── items ────────────────────────────────────────────────────────────────────────

export type MessageItem = {
  kind: "message";
  key: string;
  role: Role;
  parts: ChatPart[];
  /** The model that wrote an assistant message. "" when none was recorded — never a guess. */
  model: string;
  /** How long that model call took; null when it has no end time, or there is no such call. */
  latencyMs: number | null;
  /** Hidden until "Show details". `spanId` is the model call that wrote an assistant message. */
  detail: { spanId: string; tokens: number; cost: number; at: string };
};

export type ToolItem = {
  kind: "tool";
  key: string;
  name: string;
  /** The model that asked for the call. "" when no model call on record asked for it. */
  caller: string;
  args: string | null;
  result: string | null;
  failed: boolean;
  error: string;
  /** The tool's own duration. A call with no TOOL span was never timed: null. */
  latencyMs: number | null;
  /** Hidden until "Show details". `callerSpanId` is the model call behind `caller`. */
  detail: { spanId: string; callerSpanId: string; cost: number; at: string };
};

/** A line that stands in for something missing, so an odd turn explains itself. */
export type NoteItem = { kind: "note"; key: string; text: string; offerDetailed: boolean };

export type ChatItem = MessageItem | ToolItem | NoteItem;

const isType = (s: SpanOut, type: string) => (s.type || "").toUpperCase() === type;

const time = (ts: string | null | undefined) => (ts ? new Date(ts).getTime() : NaN);

// Where a TOOL span says which request it answers (Tracely's own recordings, the GenAI
// conventions). With one, the match is exact; without, the tool's name has to do.
const CALL_ID_KEYS = ["tracely.tool_call.id", "gen_ai.tool.call.id", "tool_call.id", "tool.call.id"];

/**
 * The model call that asked for each tool run, keyed by the TOOL span's id. Read from the record.
 * A request sits in a model call's output, so only a model call that had ended when the tool
 * started can have made it; a model call with no end time is never matched, because the record
 * does not say when its output existed. A run whose span carries a call id takes the request with
 * that id; the id is exact, so every run that carries it (a framework's retry under the same id, a
 * tool recorded twice) gets that request. The other runs, in start order, each take a request for
 * their tool's name from the latest-starting model call that had ended, and a request answers one
 * run only: a later run of the same tool (a retry that plain code made) does not reuse it, nor
 * does a run without an id take a request that a run answers by id. A run that finds no request
 * falls back to its parent when that is a model call, and otherwise maps to `null` — a tool that
 * plain code called has no model behind it, and the nearest model call in time, or some distant
 * enclosing one, would be a guess.
 */
function requesters(
  tools: SpanOut[],
  generations: SpanOut[],
  calls: Map<string, Call[]>,
  byId: Map<string, SpanOut>,
): Map<string, SpanOut | null> {
  const callIdOf = (tool: SpanOut): string => CALL_ID_KEYS.map((k) => tool.metadata?.[k]).find(Boolean) ?? "";
  // Starts are whole milliseconds and durations fractional, so a model call that ended less
  // than a millisecond after the tool started still ended before it.
  const endedBy = (g: SpanOut, tool: SpanOut): boolean => {
    const ms = durationMs(g);
    return ms != null && time(g.start_time) + ms - time(tool.start_time) < 1;
  };
  const taken = new Set<string>(); // `${span_id}#${index}` of each request a run has taken
  const found = new Map<string, SpanOut | null>();
  // Model calls are in start order, so walking back finds the latest-starting one that ended first.
  const take = (tool: SpanOut, matches: (c: Call, key: string) => boolean): boolean => {
    for (let i = generations.length - 1; i >= 0; i--) {
      const g = generations[i];
      if (!endedBy(g, tool)) continue;
      const index = (calls.get(g.span_id) ?? []).findIndex((c, j) => matches(c, `${g.span_id}#${j}`));
      if (index < 0) continue;
      taken.add(`${g.span_id}#${index}`);
      found.set(tool.span_id, g);
      return true;
    }
    return false;
  };
  // Runs with a call id go first, so a run matched by name never takes a request that a run
  // answers by id. A match by id ignores whether the request is taken: the id names it.
  for (const tool of tools) {
    const callId = callIdOf(tool);
    if (callId) take(tool, (c) => c.id === callId);
  }
  for (const tool of tools) {
    if (found.has(tool.span_id)) continue;
    const callId = callIdOf(tool);
    if (take(tool, (c, key) => !taken.has(key) && !(callId && c.id) && c.name === tool.name)) continue;
    const parent = byId.get(tool.parent_span_id);
    found.set(tool.span_id, parent && isType(parent, "GENERATION") ? parent : null);
  }
  return found;
}

/**
 * A turn's model calls, without the wrappers. A trace instrumented twice (a framework's model
 * span around the SDK's own), or an SDK that wraps its call in an outer span, records ONE call
 * as a model span inside a model span. The inner one is the call; the outer would list it
 * twice and, enclosing everything, always be the slowest step.
 */
function modelCalls(spans: SpanOut[]): SpanOut[] {
  const calls = spans.filter((s) => isType(s, "GENERATION"));
  const byId = new Map(calls.map((s) => [s.span_id, s]));
  const wrappers = new Set<string>();
  for (const call of calls) {
    const parent = byId.get(call.parent_span_id);
    if (parent && (!parent.model_id || parent.model_id === call.model_id)) wrappers.add(parent.span_id);
  }
  return calls.filter((s) => !wrappers.has(s.span_id));
}

function toolFromSpan(s: SpanOut, caller: SpanOut | null): ToolItem {
  return {
    kind: "tool",
    key: `tool:${s.span_id}`,
    name: s.name || "tool",
    caller: caller?.model_id ?? "",
    args: payload(s.input),
    result: payload(s.output),
    failed: s.level === "ERROR",
    error: s.level === "ERROR" ? s.status_message || "" : "",
    latencyMs: durationMs(s),
    detail: { spanId: s.span_id, callerSpanId: caller?.span_id ?? "", cost: s.cost || 0, at: s.start_time },
  };
}

/** Tool calls for a turn that recorded no TOOL span: the calls its model asked for, paired with
 *  the results a later model call was sent back. */
function toolsFromMessages(turn: FullTurn, generations: SpanOut[]): ToolItem[] {
  const results = new Map<string, string>();
  for (const raw of [...generations.map((s) => s.input), turn.output]) {
    for (const m of messageList(parseMaybe(raw)) ?? []) {
      // OpenAI: a `tool` message per result. Anthropic: `tool_result` blocks in a user message.
      const id = str(m.tool_call_id);
      if (msgRole(m) === "tool" && id) results.set(id, payload(m.content) ?? "");
      for (const block of Array.isArray(m.content) ? m.content : []) {
        const b = obj(block);
        if (b.type === "tool_result" && str(b.tool_use_id)) results.set(str(b.tool_use_id), payload(b.content) ?? "");
      }
    }
  }
  const items: ToolItem[] = [];
  const seen = new Set<string>();
  const sources: { raw: string | null; span: SpanOut | null }[] = [
    ...generations.map((s) => ({ raw: s.output, span: s })),
    { raw: turn.output, span: null },
  ];
  for (const { raw, span } of sources) {
    for (const c of readSide(raw, "assistant")?.calls ?? []) {
      const id = c.id || `${c.name}|${c.args ?? ""}`;
      if (seen.has(id)) continue;
      seen.add(id);
      items.push({
        kind: "tool",
        key: `call:${c.id || `n${items.length + 1}`}`, // becomes a DOM id: never the arguments
        name: c.name,
        caller: span?.model_id ?? "", // the model call whose output holds the request
        args: c.args,
        result: (c.id && results.get(c.id)) || null,
        failed: false,
        error: "",
        latencyMs: null,
        detail: { spanId: "", callerSpanId: span?.span_id ?? "", cost: 0, at: span?.start_time ?? "" },
      });
    }
  }
  return items;
}

// ── verdict ──────────────────────────────────────────────────────────────────────

export type Check = { name: string; why: string; value: string };

export type Verdict = {
  /** `none`: nothing graded it. */
  tone: "pass" | "fail" | "none";
  headline: string;
  failed: Check[];
  passed: Check[];
  /** Checks that said FAIL on a turn the verdict policy did not fail — advisory evaluators. */
  advisory: Check[];
  /** A step that reported an error. Not a verdict: a turn can recover from one and pass. */
  error: string;
};

const toCheck = (s: EvalScore): Check => ({ name: s.name, why: (s.comment || "").trim(), value: fmtScoreValue(s) });
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

function split(scores: EvalScore[]): { failed: Check[]; passed: Check[] } {
  return {
    failed: scores.filter((s) => s.verdict === "FAIL").map(toCheck),
    passed: scores.filter((s) => s.verdict === "PASS").map(toCheck),
  };
}

/**
 * A turn's verdict in plain words. Pass or fail is the backend's (`turn.verdict` follows the one
 * verdict policy — a FAIL on a non-advisory evaluator); this only words it and attaches the
 * scores that explain it. A step that errored is reported beside the verdict, never as one: the
 * policy does not fail a turn for it, and the page's verdict pill would disagree.
 * Conversation-level scores are left to `conversationVerdict`.
 */
export function turnVerdict(turn: FullTurn): Verdict {
  const { failed, passed } = split(turn.scores.filter((s) => s.evaluation_level !== "CONVERSATION"));
  const graded = failed.length + passed.length;
  const errored = turn.spans.find((s) => s.level === "ERROR");
  const error = errored ? errored.status_message || `The step "${errored.name}" reported an error.` : "";

  // `failing` is the same policy as a flag on a conversation's turns; on a single trace it is
  // also set by an errored step, which is not a failed check.
  if (turn.verdict === "FAIL" || (turn.failing === 1 && !errored)) {
    const headline =
      failed.length === 0 ? "Failed its checks"
      : graded === 1 ? "Failed its check"
      : `Failed ${failed.length} of ${plural(graded, "check")}`;
    return { tone: "fail", headline, failed, passed, advisory: [], error };
  }
  if (passed.length > 0 || turn.verdict === "PASS") {
    const headline =
      passed.length === 0 ? "Passed its checks"
      : failed.length > 0 ? `Passed ${plural(passed.length, "check")}`
      : passed.length === 1 ? "Passed its check"
      : `Passed all ${passed.length} checks`;
    return { tone: "pass", headline, failed: [], passed, advisory: failed, error };
  }
  return { tone: "none", headline: "No checks ran on this turn", failed: [], passed: [], advisory: failed, error };
}

/** The checks that grade the conversation as a whole. Any FAIL fails it — the same reading the
 *  page's verdict pill uses (`lib/conversation.ts`). */
export function conversationVerdict(scores: EvalScore[]): Verdict {
  const { failed, passed } = split(scores);
  const base = { failed, passed, advisory: [], error: "" };
  if (failed.length > 0) {
    return { ...base, tone: "fail", headline: `The conversation failed ${failed.length} of ${plural(failed.length + passed.length, "check")}` };
  }
  if (passed.length > 0) {
    return { ...base, tone: "pass", headline: passed.length === 1 ? "The conversation passed its check" : `The conversation passed all ${passed.length} checks` };
  }
  return { ...base, tone: "none", headline: "No checks ran on the conversation as a whole" };
}

// ── steps ────────────────────────────────────────────────────────────────────────

export type Step = {
  key: string;
  kind: "model" | "tool";
  /** The model, or the tool. A model call that recorded no model goes by its span's name. */
  name: string;
  /** The step's own duration; null when the span has no end time. */
  ms: number | null;
  /** Its bar: where it starts and how long it is, as fractions (0–1) of the turn. */
  offset: number;
  share: number;
  slowest: boolean;
  failed: boolean;
  /** Key of the chat item to scroll to: its tool line, the reply it wrote, or the first tool it
   *  asked for. "" when the step has none. */
  target: string;
  /** Hidden until "Show details". */
  detail: { spanId: string; tokens: number; cost: number };
};

export type TurnSteps = {
  /** Model calls and tool runs, in start order. Empty for a turn with fewer than two. */
  steps: Step[];
  totalMs: number;
  /** Time no step accounts for (framework overhead, waiting, untraced work) and where it lies.
   *  Steps that ran at the same time are counted once, so steps + other is never more than the
   *  turn took. */
  otherMs: number;
  gaps: { offset: number; share: number }[];
  /** Too many to read at a glance: one summary line until opened. */
  collapsed: boolean;
};

/** A turn with more steps than this opens as a summary line. */
export const STEPS_OPEN_MAX = 6;

/**
 * A turn's model calls and tool runs as a small waterfall. Bars are placed where the step ran,
 * so two tools that ran in parallel overlap instead of adding up. `items` is the turn's chat,
 * to point each step at what it produced.
 */
export function turnSteps(turn: FullTurn, items: ChatItem[]): TurnSteps {
  const spans = sortSpans(turn.spans);
  const calls = new Set(modelCalls(spans));
  const work = spans.filter((s) => calls.has(s) || isType(s, "TOOL"));
  if (work.length < 2) return { steps: [], totalMs: 0, otherMs: 0, gaps: [], collapsed: false };

  const starts = spans.map((s) => time(s.start_time)).filter(Number.isFinite);
  const t0 = Math.min(...starts);
  if (!Number.isFinite(t0)) return { steps: [], totalMs: 0, otherMs: 0, gaps: [], collapsed: false };
  const lastEnd = Math.max(...spans.map((s) => time(s.start_time) + (durationMs(s) ?? 0)).filter(Number.isFinite));
  const totalMs = Math.max(turn.latency_ms || 0, lastEnd - t0, 0);
  const clip = (ms: number) => Math.min(Math.max(ms, 0), totalMs);
  const frac = (ms: number) => (totalMs > 0 ? ms / totalMs : 0);

  const reply = items.find((i) => i.kind === "message" && i.role === "assistant") as MessageItem | undefined;
  const targetOf = (s: SpanOut): string => {
    if (isType(s, "TOOL")) return `tool:${s.span_id}`;
    if (reply && reply.detail.spanId === s.span_id) return reply.key;
    const asked = items.find((i) => i.kind === "tool" && i.detail.callerSpanId === s.span_id);
    return asked?.key ?? "";
  };

  const timed: [number, number][] = [];
  const steps: Step[] = work.map((s) => {
    const ms = durationMs(s);
    const from = clip(time(s.start_time) - t0);
    const to = ms == null ? from : clip(from + ms);
    if (to > from) timed.push([from, to]);
    return {
      key: s.span_id,
      kind: isType(s, "TOOL") ? "tool" : "model",
      name: isType(s, "TOOL") ? s.name || "tool" : s.model_id || s.name || "model call",
      ms,
      offset: frac(from),
      share: frac(to - from),
      slowest: false,
      failed: s.level === "ERROR",
      target: targetOf(s),
      detail: { spanId: s.span_id, tokens: s.tokens || 0, cost: s.cost || 0 },
    };
  });

  // Slowest by the time a step spent itself, less the steps inside it: a tool that hands over to
  // a sub-agent contains that agent's model calls, and is not slow because they are. Its other
  // internals (a retriever, an HTTP request) are its own work and still count. A step's parent
  // here is its closest enclosing step, through any spans that are not steps.
  const byId = new Map(spans.map((s) => [s.span_id, s]));
  const stepIds = new Set(work.map((s) => s.span_id));
  const enclosingStep = (s: SpanOut): string => {
    const seen = new Set<string>();
    let p = byId.get(s.parent_span_id);
    while (p && !stepIds.has(p.span_id) && !seen.has(p.span_id)) {
      seen.add(p.span_id);
      p = byId.get(p.parent_span_id);
    }
    return p && stepIds.has(p.span_id) ? p.span_id : "";
  };
  const nested = work.map((s) => ({ ...s, parent_span_id: enclosingStep(s) }));
  const own = (i: number) => selfMs(work[i], nested) ?? steps[i].ms ?? 0;
  const measured = steps.map((_, i) => i).filter((i) => steps[i].ms != null);
  if (measured.length > 1) steps[measured.reduce((a, b) => (own(b) > own(a) ? b : a))].slowest = true;

  // What the steps cover, overlaps counted once; the rest of the turn is "other".
  timed.sort((x, y) => x[0] - y[0]);
  const gaps: TurnSteps["gaps"] = [];
  let covered = 0;
  let cursor = 0;
  // Span durations are fractional and starts are whole milliseconds, so steps that touch leave
  // a residue of 1e-13 ms: under a millisecond is not a gap.
  const gap = (from: number, to: number) => {
    if (to - from >= 1) gaps.push({ offset: frac(from), share: frac(to - from) });
  };
  for (const [from, to] of timed) {
    gap(cursor, from);
    if (to > cursor) {
      covered += to - Math.max(from, cursor);
      cursor = to;
    }
  }
  gap(cursor, totalMs);
  const otherMs = gaps.length > 0 ? Math.round(totalMs - covered) : 0;

  return { steps, totalMs, otherMs, gaps, collapsed: steps.length > STEPS_OPEN_MAX };
}

// ── turns ────────────────────────────────────────────────────────────────────────

export type ChatTurn = {
  traceId: string;
  /** 1-based position in the conversation. */
  n: number;
  items: ChatItem[];
  steps: TurnSteps;
  verdict: Verdict;
  /** "" for a real agent run; `eval` | `sim` | `assistant` | `audit` for one of Tracely's own. */
  internalKind: string;
  detail: { at: string; latencyMs: number; tokens: number; cost: number; steps: number };
};

const spoken = (parts: ChatPart[]) => parts.map((p) => (p.kind === "text" ? p.text : "")).join("\n").trim();

export function toChatTurn(turn: FullTurn, n: number): ChatTurn {
  const spans = sortSpans(turn.spans);
  const generations = modelCalls(spans);
  const items: ChatItem[] = [];

  // The run's own input can be an empty shell (LangGraph's root records `content: ""`, the text
  // sits one level down) — then the first model call that was sent a user message has it.
  let userParts = toParts(readSide(turn.input, "user")?.content);
  for (const g of generations) {
    if (userParts.length > 0) break;
    userParts = toParts(readSide(g.input, "user")?.content);
  }
  if (userParts.length > 0) {
    items.push({
      kind: "message",
      key: `user:${turn.trace_id}`,
      role: "user",
      parts: userParts,
      model: "",
      latencyMs: null,
      detail: { spanId: "", tokens: 0, cost: 0, at: turn.ts },
    });
  }

  const said = new Map(generations.map((g) => [g.span_id, readSide(g.output, "assistant")]));
  const toolSpans = spans.filter((s) => isType(s, "TOOL"));
  let tools: ToolItem[];
  if (toolSpans.length > 0) {
    const asked = new Map(generations.map((g) => [g.span_id, said.get(g.span_id)?.calls ?? []]));
    const byId = new Map(spans.map((s) => [s.span_id, s]));
    const callers = requesters(toolSpans, generations, asked, byId);
    tools = toolSpans.map((s) => toolFromSpan(s, callers.get(s.span_id) ?? null));
  } else {
    tools = toolsFromMessages(turn, generations);
  }
  items.push(...tools);

  const replyParts = toParts(readSide(turn.output, "assistant")?.content);
  if (replyParts.length > 0) {
    // The model call that wrote the reply: the latest one whose output IS the reply. Its model is
    // the reply's model, and when it recorded none the reply names none. A turn can end on
    // another model's call (a sub-agent, a guard), so "the last call" is only a fallback — for a
    // reply the run reshaped after the model wrote it — and only while every model call of the
    // turn used the same model, which is then the reply's. With several models and no match,
    // the record does not say who wrote it: no model, no duration.
    const latest = [...generations].reverse();
    const words = spoken(replyParts);
    const models = new Set(generations.map((g) => g.model_id).filter(Boolean));
    const oneModel = models.size <= 1;
    const matched = words ? latest.find((g) => spoken(toParts(said.get(g.span_id)?.content)) === words) : undefined;
    const writer = matched || (oneModel ? latest.find((s) => s.output) : undefined);
    items.push({
      kind: "message",
      key: `assistant:${turn.trace_id}`,
      role: "assistant",
      parts: replyParts,
      // `turn.model` is the turn's heaviest model call: the writer only if there was one model.
      model: matched ? matched.model_id : writer?.model_id || (oneModel ? [...models][0] || turn.model || "" : ""),
      latencyMs: writer ? durationMs(writer) : null,
      detail: {
        spanId: writer?.span_id ?? "",
        tokens: writer?.tokens ?? 0,
        cost: writer?.cost ?? 0,
        at: writer?.end_time ?? writer?.start_time ?? "",
      },
    });
  } else if (tools.length > 0) {
    items.push({
      kind: "note",
      key: `note:${turn.trace_id}`,
      text: "The assistant called tools here and wrote no reply.",
      offerDetailed: false,
    });
  } else if (userParts.length > 0) {
    items.push({
      kind: "note",
      key: `note:${turn.trace_id}`,
      text: "No reply was recorded for this message.",
      offerDetailed: turn.spans.length > 0,
    });
  } else {
    items.push({
      kind: "note",
      key: `note:${turn.trace_id}`,
      text:
        turn.spans.length > 0
          ? `This turn recorded ${plural(turn.spans.length, "step")} and no chat messages.`
          : "Nothing was recorded for this turn.",
      offerDetailed: turn.spans.length > 0,
    });
  }

  return {
    traceId: turn.trace_id,
    n,
    items,
    steps: turnSteps(turn, items),
    verdict: turnVerdict(turn),
    internalKind: turn.spans.find((s) => s.metadata?.["tracely.internal.kind"])?.metadata["tracely.internal.kind"] ?? "",
    detail: { at: turn.ts, latencyMs: turn.latency_ms, tokens: turn.tokens, cost: turn.cost, steps: turn.spans.length },
  };
}

export function toChat(turns: FullTurn[]): ChatTurn[] {
  return turns.map((t, i) => toChatTurn(t, i + 1));
}

/** "3 turns · 1 failed · 2 passed" — the conversation at a glance. */
export function chatSummary(turns: ChatTurn[]): string {
  const count = (tone: Verdict["tone"]) => turns.filter((t) => t.verdict.tone === tone).length;
  const failed = count("fail");
  const passed = count("pass");
  const unchecked = count("none");
  const errors = turns.filter((t) => t.verdict.error).length;
  return [
    plural(turns.length, "turn"),
    failed > 0 ? `${failed} failed` : "",
    passed > 0 ? `${passed} passed` : "",
    unchecked > 0 && unchecked < turns.length ? `${unchecked} not checked` : "",
    errors > 0 ? `${errors} with an error` : "",
  ].filter(Boolean).join(" · ");
}

// ── long text ────────────────────────────────────────────────────────────────────

/** Past either of these a message opens collapsed… */
export const LONG_CHARS = 900;
export const LONG_LINES = 14;
/** …to about this much, so collapsing never hides only a line or two. */
const SHOWN_CHARS = 600;
const SHOWN_LINES = 10;

export function clampText(text: string): { head: string; hidden: number } {
  const lines = text.split("\n");
  if (text.length <= LONG_CHARS && lines.length <= LONG_LINES) return { head: text, hidden: 0 };
  let head = lines.slice(0, SHOWN_LINES).join("\n");
  if (head.length > SHOWN_CHARS) {
    head = head.slice(0, SHOWN_CHARS);
    const space = head.lastIndexOf(" ");
    if (space > SHOWN_CHARS - 60) head = head.slice(0, space); // end on a word, not inside one
  }
  head = head.trimEnd();
  return { head, hidden: text.length - head.length };
}
