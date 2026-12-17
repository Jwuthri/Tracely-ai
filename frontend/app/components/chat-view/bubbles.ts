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
  /** Hidden until "Show details". `spanId` is the model call that wrote an assistant message. */
  detail: { spanId: string; model: string; tokens: number; latencyMs: number | null; at: string };
};

export type ToolItem = {
  kind: "tool";
  key: string;
  name: string;
  args: string | null;
  result: string | null;
  failed: boolean;
  error: string;
  detail: { spanId: string; latencyMs: number | null; at: string };
};

/** A line that stands in for something missing, so an odd turn explains itself. */
export type NoteItem = { kind: "note"; key: string; text: string; offerDetailed: boolean };

export type ChatItem = MessageItem | ToolItem | NoteItem;

const isType = (s: SpanOut, type: string) => (s.type || "").toUpperCase() === type;

function toolFromSpan(s: SpanOut): ToolItem {
  return {
    kind: "tool",
    key: `tool:${s.span_id}`,
    name: s.name || "tool",
    args: payload(s.input),
    result: payload(s.output),
    failed: s.level === "ERROR",
    error: s.level === "ERROR" ? s.status_message || "" : "",
    detail: { spanId: s.span_id, latencyMs: durationMs(s), at: s.start_time },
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
        key: `call:${id}`,
        name: c.name,
        args: c.args,
        result: (c.id && results.get(c.id)) || null,
        failed: false,
        error: "",
        detail: { spanId: span?.span_id ?? "", latencyMs: null, at: span?.start_time ?? "" },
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

// ── turns ────────────────────────────────────────────────────────────────────────

export type ChatTurn = {
  traceId: string;
  /** 1-based position in the conversation. */
  n: number;
  items: ChatItem[];
  verdict: Verdict;
  /** "" for a real agent run; `eval` | `sim` | `assistant` | `audit` for one of Tracely's own. */
  internalKind: string;
  detail: { at: string; latencyMs: number; tokens: number; cost: number; steps: number };
};

export function toChatTurn(turn: FullTurn, n: number): ChatTurn {
  const spans = sortSpans(turn.spans);
  const generations = spans.filter((s) => isType(s, "GENERATION"));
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
      detail: { spanId: "", model: "", tokens: 0, latencyMs: null, at: turn.ts },
    });
  }

  const toolSpans = spans.filter((s) => isType(s, "TOOL"));
  const tools = toolSpans.length > 0 ? toolSpans.map(toolFromSpan) : toolsFromMessages(turn, generations);
  items.push(...tools);

  const writer = [...generations].reverse().find((s) => s.output);
  const replyParts = toParts(readSide(turn.output, "assistant")?.content);
  if (replyParts.length > 0) {
    items.push({
      kind: "message",
      key: `assistant:${turn.trace_id}`,
      role: "assistant",
      parts: replyParts,
      detail: {
        spanId: writer?.span_id ?? "",
        model: writer?.model_id || turn.model || "",
        tokens: writer?.tokens ?? 0,
        latencyMs: writer ? durationMs(writer) : null,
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
