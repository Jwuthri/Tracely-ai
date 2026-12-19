import { describe, expect, it } from "vitest";
import type { EvalScore, FullTurn, SpanOut } from "@/app/lib/api";
import {
  chatSummary,
  clampText,
  conversationVerdict,
  LONG_CHARS,
  readSide,
  toChat,
  toChatTurn,
  STEPS_OPEN_MAX,
  toParts,
  turnSteps,
  turnVerdict,
  type ChatItem,
} from "./bubbles";

/* The payloads are the wire shapes the trace table is tested against (`content.test.tsx`): a
   whole message history as a turn's input, an assistant turn that only calls tools, an image
   spelled three ways. The conversation view must turn each into something a person can read —
   or say plainly that there is nothing to read. */

let seq = 0;
function span(over: Partial<SpanOut> = {}): SpanOut {
  seq += 1;
  return {
    span_id: `s${seq}`,
    parent_span_id: "",
    name: "step",
    type: "CHAIN",
    level: "DEFAULT",
    status_message: "",
    start_time: new Date(Date.UTC(2026, 5, 14, 10, 0, seq)).toISOString(), // later spans start later
    end_time: null,
    latency_ms: 120,
    agent_id: "",
    agent_run_id: "",
    turn_id: "",
    step_name: "",
    model_id: "",
    tokens: 0,
    cost: 0,
    metadata: {},
    input: null,
    output: null,
    ...over,
  };
}

function turn(over: Partial<FullTurn> = {}): FullTurn {
  return {
    trace_id: "trace-1",
    input: "Where is my order ORD-4471?",
    output: "It is out for delivery.",
    tokens: 120,
    cost: 0.0004,
    latency_ms: 900,
    ts: "2026-06-14T10:00:00Z",
    failing: 0,
    scores: [],
    verdict: null,
    spans: [],
    ...over,
  };
}

function score(over: Partial<EvalScore> = {}): EvalScore {
  return {
    name: "Answers the question",
    evaluation_level: "TRACE",
    observation_id: null,
    value: 1,
    verdict: "PASS",
    comment: "",
    data_type: "BOOLEAN",
    ...over,
  };
}

const T0 = Date.UTC(2026, 5, 14, 10, 0, 0);
/** A span that starts `startMs` into the turn and runs for `ms` (null = it never ended). */
function timed(startMs: number, ms: number | null, over: Partial<SpanOut> = {}): SpanOut {
  return span({ start_time: new Date(T0 + startMs).toISOString(), latency_ms: ms, end_time: null, ...over });
}
/** A model call's output that asks for tools, the way OpenAI spells it. */
const asks = (...calls: [name: string, id: string][]) =>
  JSON.stringify({
    role: "assistant",
    content: "",
    tool_calls: calls.map(([name, id]) => ({ id, type: "function", function: { name, arguments: "{}" } })),
  });
const tool = (items: ChatItem[], name: string, nth = 0) =>
  items.filter((i) => i.kind === "tool" && i.name === name)[nth];

const kinds = (items: ChatItem[]) => items.map((i) => (i.kind === "message" ? i.role : i.kind));
const text = (item: ChatItem | undefined) =>
  item?.kind === "message" ? item.parts.map((p) => (p.kind === "text" ? p.text : `<${p.kind}>`)).join("|") : "";

describe("a turn → bubbles", () => {
  it("is the user message, one line per tool call, then the reply", () => {
    const t = toChatTurn(
      turn({
        spans: [
          span({ type: "GENERATION", model_id: "gpt-4o", output: JSON.stringify({ role: "assistant", content: "" }) }),
          span({ type: "TOOL", name: "search_orders", input: '{"order_id":"ORD-4471"}', output: '{"status":"out for delivery"}' }),
          span({ type: "GENERATION", model_id: "gpt-4o", tokens: 80, output: "It is out for delivery." }),
        ],
      }),
      1,
    );
    expect(kinds(t.items)).toEqual(["user", "tool", "assistant"]);
    expect(text(t.items[0])).toBe("Where is my order ORD-4471?");
    expect(t.items[1]).toMatchObject({ name: "search_orders", args: '{"order_id":"ORD-4471"}', result: '{"status":"out for delivery"}', failed: false });
    expect(text(t.items[2])).toBe("It is out for delivery.");
    // shown on the bubble: the model that wrote the reply and how long that call took;
    // behind "Show details": its tokens
    expect(t.items[2]).toMatchObject({ model: "gpt-4o", latencyMs: 120, detail: { tokens: 80 } });
  });

  it("takes each side's LAST message when the payload is the whole history", () => {
    const history = [
      { role: "system", content: "You are a support agent." },
      { role: "user", content: "first question" },
      { role: "assistant", content: "first answer" },
      { role: "user", content: "second question" },
    ];
    const t = toChatTurn(
      turn({
        input: JSON.stringify({ messages: history }),
        output: JSON.stringify({ messages: [...history, { type: "ai", content: "second answer" }] }),
      }),
      2,
    );
    expect(kinds(t.items)).toEqual(["user", "assistant"]);
    expect(text(t.items[0])).toBe("second question");
    expect(text(t.items[1])).toBe("second answer");
  });

  it("finds the user's words in a model call when the run's own input is an empty shell", () => {
    // LangGraph's root records [{role:"user", content:""}]; the text sits one level down
    const t = toChatTurn(
      turn({
        input: JSON.stringify([{ role: "user", content: "" }]),
        spans: [span({ type: "GENERATION", input: JSON.stringify([{ role: "user", content: "refund please" }]), output: "Done." })],
      }),
      1,
    );
    expect(text(t.items[0])).toBe("refund please");
  });

  it("reads a prompt-shaped argument as the message and leaves other arguments as data", () => {
    expect(toParts(readSide(JSON.stringify({ question: "how long is the warranty?" }), "user")?.content)).toEqual([
      { kind: "text", text: "how long is the warranty?" },
    ]);
    const parts = toParts(readSide(JSON.stringify({ order_id: "ORD-4471" }), "user")?.content);
    expect(parts).toHaveLength(1);
    expect(parts[0].kind).toBe("data");
  });

  it("reads a reply recorded under a name, the way the table does", () => {
    // a framework's root span returns {output: "…"}; that is the reply, not a JSON document
    const said = (raw: unknown) => toParts(readSide(JSON.stringify(raw), "assistant")?.content);
    expect(said({ output: "It shipped yesterday." })).toEqual([{ kind: "text", text: "It shipped yesterday." }]);
    expect(said({ response: "Yes." })).toEqual([{ kind: "text", text: "Yes." }]);
    expect(said({ content: "Plain content." })).toEqual([{ kind: "text", text: "Plain content." }]);
    expect(said({ output: { role: "assistant", content: "Nested message." } })).toEqual([{ kind: "text", text: "Nested message." }]);
    expect(said({ output: [{ role: "user", content: "q" }, { role: "assistant", content: "Nested list." }] })).toEqual([
      { kind: "text", text: "Nested list." },
    ]);
    // …but a nested object that is not a message stays data, whole
    expect(said({ output: { status: "ok", items: 3 } })[0].kind).toBe("data");
  });

  it("shows a JSON reply as data, not as a bubble of braces", () => {
    const t = toChatTurn(turn({ output: '{"verdict":"PASS","reason":"grounded"}' }), 1);
    const reply = t.items[t.items.length - 1];
    expect(reply.kind === "message" && reply.parts[0]).toMatchObject({ kind: "data" });
  });
});

describe("odd turns explain themselves", () => {
  it("a turn with only spans says so and offers the detailed view", () => {
    const t = toChatTurn(turn({ input: null, output: null, spans: [span(), span()] }), 1);
    expect(t.items).toHaveLength(1);
    expect(t.items[0]).toMatchObject({ kind: "note", offerDetailed: true });
    expect(t.items[0].kind === "note" && t.items[0].text).toContain("2 steps");
  });

  it("a turn with nothing at all still renders one line", () => {
    const t = toChatTurn(turn({ input: null, output: null }), 1);
    expect(t.items).toEqual([expect.objectContaining({ kind: "note", offerDetailed: false })]);
  });

  it("tool calls and no assistant text: the tools are listed and the silence is named", () => {
    const call = { id: "c1", type: "function", function: { name: "lookup_order", arguments: '{"id":"4471"}' } };
    const t = toChatTurn(
      turn({
        output: JSON.stringify({ role: "assistant", content: "", tool_calls: [call] }),
        spans: [
          span({ type: "GENERATION", output: JSON.stringify({ role: "assistant", content: "", tool_calls: [call] }) }),
          // the next model call is sent the tool's answer back
          span({
            type: "GENERATION",
            input: JSON.stringify([
              { role: "user", content: "Where is my order ORD-4471?" },
              { role: "assistant", content: "", tool_calls: [call] },
              { role: "tool", tool_call_id: "c1", content: '{"status":"shipped"}' },
            ]),
          }),
        ],
      }),
      1,
    );
    expect(kinds(t.items)).toEqual(["user", "tool", "note"]);
    // no TOOL span was recorded: the call comes from the message, once, with its result paired
    expect(t.items[1]).toMatchObject({ name: "lookup_order", args: '{"id":"4471"}', result: '{"status":"shipped"}' });
    expect(t.items[2].kind === "note" && t.items[2].text).toMatch(/called tools/);
  });

  it("pairs an Anthropic tool_use with the tool_result sent back in a user message", () => {
    const t = toChatTurn(
      turn({
        output: "Refunded.",
        spans: [
          span({ type: "GENERATION", output: JSON.stringify({ role: "assistant", content: [{ type: "tool_use", id: "tu1", name: "get_refund", input: { order: "A1" } }] }) }),
          span({
            type: "GENERATION",
            input: JSON.stringify([
              { role: "user", content: "refund A1" },
              { role: "user", content: [{ type: "tool_result", tool_use_id: "tu1", content: "refunded 20.00" }] },
            ]),
            output: "Refunded.",
          }),
        ],
      }),
      1,
    );
    expect(t.items[1]).toMatchObject({ kind: "tool", name: "get_refund", result: "refunded 20.00" });
  });

  it("a user message with no reply recorded says so", () => {
    const t = toChatTurn(turn({ output: null, spans: [span()] }), 1);
    expect(kinds(t.items)).toEqual(["user", "note"]);
  });

  it("marks a failed tool call and keeps its error", () => {
    const t = toChatTurn(
      turn({ spans: [span({ type: "TOOL", name: "charge_card", level: "ERROR", status_message: "card declined" })] }),
      1,
    );
    expect(t.items[1]).toMatchObject({ kind: "tool", failed: true, error: "card declined", result: null });
  });

  it("flags one of Tracely's own runs", () => {
    const t = toChatTurn(
      turn({
        input: "You are a strict judge. Grade the answer.",
        output: '{"verdict":"PASS"}',
        spans: [span({ type: "GENERATION", metadata: { "tracely.internal.kind": "eval" } })],
      }),
      1,
    );
    expect(t.internalKind).toBe("eval");
    expect(t.verdict.tone).toBe("none"); // internal runs are never graded
    expect(toChatTurn(turn(), 1).internalKind).toBe("");
  });
});

describe("media in a message", () => {
  it("draws an image whichever provider spelled it, next to the text", () => {
    const parts = toParts([
      { type: "text", text: "what is this?" },
      { type: "image_url", image_url: { url: "https://x/y.png" } },
      { type: "image", source: { type: "base64", media_type: "image/png", data: "iVBORw0KGgoAAAANSUhEUgAAAAEAAAAB" } },
    ]);
    expect(parts.map((p) => p.kind)).toEqual(["text", "image", "image"]);
    expect(parts[1]).toMatchObject({ url: "https://x/y.png" });
    expect(parts[2].kind === "image" && parts[2].url.startsWith("data:image/png;base64,")).toBe(true);
  });

  it("plays audio it was given and names audio it was not", () => {
    const [clip] = toParts([{ type: "input_audio", input_audio: { data: "UklGRiQAAABXQVZFZm10IBAAAAAB", format: "wav" } }]);
    expect(clip).toMatchObject({ kind: "audio", url: "data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAAB" });
    const [bare] = toParts([{ type: "audio", data: "…" }]);
    expect(bare).toMatchObject({ kind: "audio", url: null });
    const [linked] = toParts([{ type: "audio_url", audio_url: { url: "https://x/clip.mp3" } }]);
    expect(linked).toMatchObject({ kind: "audio", url: "https://x/clip.mp3" });
  });

  it("never hands a script-capable URL to the player", () => {
    const [clip] = toParts([{ type: "audio_url", audio_url: { url: "javascript:alert(1)" } }]);
    expect(clip).toMatchObject({ kind: "audio", url: null });
  });

  it("resolves Tracely's own media reference through the asset proxy, with its transcript", () => {
    const sha = "a".repeat(64);
    const [voice] = toParts([{ asset: sha, mime: "audio/mpeg", kind: "audio", name: "voice.mp3", text: "call me back" }]);
    expect(voice).toEqual({ kind: "audio", url: `/api/audit-assets/${sha}`, label: "voice.mp3", transcript: "call me back" });
    const [picture] = toParts([{ type: "asset", asset: sha, mime: "image/png" }]);
    expect(picture).toMatchObject({ kind: "image", url: `/api/audit-assets/${sha}` });
    // not a hash → not a path into our own origin
    expect(toParts([{ asset: "../../etc/passwd", mime: "image/png" }])[0].kind).toBe("data");
  });

  it("keeps a document as a file chip", () => {
    expect(toParts([{ type: "document", filename: "invoice.pdf" }])).toEqual([{ kind: "file", url: null, label: "invoice.pdf" }]);
  });

  it("leaves reasoning and tool traffic out of the bubble", () => {
    const content = [
      { type: "thinking", thinking: "the user wants a refund" },
      { type: "text", text: "Let me check." },
      { type: "tool_use", id: "t1", name: "get_refund", input: { order: "A1" } },
    ];
    expect(toParts(content)).toEqual([{ kind: "text", text: "Let me check." }]);
    // …and the tool_use block becomes the tool line instead
    const t = toChatTurn(turn({ output: JSON.stringify({ role: "assistant", content }) }), 1);
    expect(kinds(t.items)).toEqual(["user", "tool", "assistant"]);
    expect(t.items[1]).toMatchObject({ name: "get_refund", args: '{"order":"A1"}' });
  });

  it("is empty for nothing", () => {
    expect(toParts(null)).toEqual([]);
    expect(toParts("")).toEqual([]);
    expect(toParts("   ")).toEqual([]);
    expect(toParts([])).toEqual([]);
  });
});

describe("which model answered", () => {
  it("is the model call that wrote the reply, not the last call of the turn", () => {
    const t = toChatTurn(
      turn({
        output: "Your refund is on its way.",
        spans: [
          timed(0, 400, { type: "GENERATION", model_id: "gpt-4o-mini", output: asks(["get_refund", "c1"]) }),
          timed(400, 300, { type: "TOOL", name: "get_refund" }),
          timed(700, 900, { span_id: "writer", type: "GENERATION", model_id: "claude-sonnet-5-5", tokens: 210, cost: 0.002, output: "Your refund is on its way." }),
          // a guard model has the last word in the trace, not in the conversation
          timed(1600, 150, { type: "GENERATION", model_id: "gpt-4o-mini", output: "SAFE" }),
        ],
      }),
      1,
    );
    expect(t.items[t.items.length - 1]).toMatchObject({
      role: "assistant",
      model: "claude-sonnet-5-5",
      latencyMs: 900,
      detail: { spanId: "writer", tokens: 210, cost: 0.002 },
    });
  });

  it("falls back to the last model call when the run reshaped the reply, then to the turn's model", () => {
    const reshaped = toChatTurn(turn({ output: "Hi! It shipped.", spans: [timed(0, 500, { type: "GENERATION", model_id: "gpt-4o", output: "it shipped" })] }), 1);
    expect(reshaped.items[1]).toMatchObject({ model: "gpt-4o", latencyMs: 500 });
    const noCalls = toChatTurn(turn({ model: "gpt-4o" }), 1);
    expect(noCalls.items[1]).toMatchObject({ model: "gpt-4o", latencyMs: null });
  });

  it("names no model when several were used and none of their outputs is the reply", () => {
    // the run reshaped the reply, and two models spoke: the record does not say who wrote it
    const t = toChatTurn(
      turn({
        output: "Hi! Your refund is on its way.",
        model: "claude-sonnet-5-5", // the turn's heaviest call, not necessarily the writer
        spans: [
          timed(0, 900, { type: "GENERATION", model_id: "claude-sonnet-5-5", output: "refund is on its way" }),
          timed(900, 150, { type: "GENERATION", model_id: "gpt-4o-mini", output: "SAFE" }),
        ],
      }),
      1,
    );
    expect(t.items[1]).toMatchObject({ role: "assistant", model: "", latencyMs: null, detail: { spanId: "" } });
  });

  it("reads a model span wrapped in a model span as one call: the inner one", () => {
    // a framework's model span around the SDK's own span for the same request
    const t = toChatTurn(
      turn({
        spans: [
          timed(0, 1000, { span_id: "outer", type: "GENERATION", model_id: "gpt-4o", output: "It is out for delivery." }),
          timed(10, 980, { span_id: "inner", type: "GENERATION", model_id: "gpt-4o", parent_span_id: "outer", output: "It is out for delivery." }),
          timed(1000, 200, { span_id: "t1", type: "TOOL", name: "log_reply" }),
        ],
      }),
      1,
    );
    expect(t.items.find((i) => i.kind === "message" && i.role === "assistant")).toMatchObject({ latencyMs: 980, detail: { spanId: "inner" } });
    expect(t.steps.steps.map((s) => s.key)).toEqual(["inner", "t1"]);
  });

  it("names no model when none was recorded", () => {
    const t = toChatTurn(turn({ spans: [timed(0, 500, { type: "GENERATION", output: "It is out for delivery." })] }), 1);
    expect(t.items[1]).toMatchObject({ role: "assistant", model: "", latencyMs: 500 });
    expect(toChatTurn(turn(), 1).items[1]).toMatchObject({ model: "", latencyMs: null });
    // a user message has no model and no duration
    expect(t.items[0]).toMatchObject({ role: "user", model: "", latencyMs: null });
  });

  it("names no model when the call that wrote the reply recorded none, though another call did", () => {
    const t = toChatTurn(
      turn({
        output: "Your refund is on its way.",
        spans: [
          timed(0, 400, { type: "GENERATION", model_id: "gpt-4o-mini", output: asks(["get_refund", "c1"]) }),
          timed(400, 300, { type: "TOOL", name: "get_refund" }),
          // a provider the instrumentation did not recognise: the call is on record, its model is not
          timed(700, 900, { span_id: "writer", type: "GENERATION", output: "Your refund is on its way." }),
        ],
      }),
      1,
    );
    expect(t.items[t.items.length - 1]).toMatchObject({ role: "assistant", model: "", latencyMs: 900, detail: { spanId: "writer" } });
  });

  it("gives a model call with no end time no duration", () => {
    const t = toChatTurn(turn({ spans: [timed(0, null, { type: "GENERATION", model_id: "gpt-4o", output: "It is out for delivery." })] }), 1);
    expect(t.items[1]).toMatchObject({ model: "gpt-4o", latencyMs: null });
  });
});

describe("which model called a tool", () => {
  it("is the closest earlier model call that asked for it, with the tool's own duration", () => {
    const t = toChatTurn(
      turn({
        spans: [
          timed(0, 300, { span_id: "g1", type: "GENERATION", model_id: "gpt-4o-mini", output: asks(["search_orders", "c1"]) }),
          timed(300, 250, { type: "TOOL", name: "search_orders" }),
          timed(600, 300, { span_id: "g2", type: "GENERATION", model_id: "claude-sonnet-5-5", output: asks(["search_orders", "c2"]) }),
          timed(900, 700, { type: "TOOL", name: "search_orders" }),
        ],
      }),
      1,
    );
    expect(tool(t.items, "search_orders", 0)).toMatchObject({ caller: "gpt-4o-mini", latencyMs: 250, detail: { callerSpanId: "g1" } });
    expect(tool(t.items, "search_orders", 1)).toMatchObject({ caller: "claude-sonnet-5-5", latencyMs: 700, detail: { callerSpanId: "g2" } });
  });

  it("matches on the call id when the tool span carries one", () => {
    // by name alone the later call (g2) would win; the id says g1 asked
    const t = toChatTurn(
      turn({
        spans: [
          timed(0, 300, { span_id: "g1", type: "GENERATION", model_id: "gpt-4o-mini", output: asks(["search_orders", "c1"]) }),
          timed(300, 300, { span_id: "g2", type: "GENERATION", model_id: "claude-sonnet-5-5", output: asks(["search_orders", "c2"]) }),
          timed(700, 100, { type: "TOOL", name: "search_orders", metadata: { "tracely.tool_call.id": "c1" } }),
        ],
      }),
      1,
    );
    expect(tool(t.items, "search_orders")).toMatchObject({ caller: "gpt-4o-mini" });
  });

  it("is never a model call that was still running when the tool started", () => {
    // two sub-agents run side by side and both ask for web_search; the TOOL spans carry no call id
    const t = toChatTurn(
      turn({
        spans: [
          timed(0, 1000, { span_id: "a", type: "GENERATION", model_id: "gpt-4o", output: asks(["web_search", "ca"]) }),
          timed(200, 1800, { span_id: "b", type: "GENERATION", model_id: "claude-sonnet-5-5", output: asks(["web_search", "cb"]) }),
          timed(1000, 500, { span_id: "t1", type: "TOOL", name: "web_search" }),
          timed(2000, 500, { span_id: "t2", type: "TOOL", name: "web_search" }),
        ],
      }),
      1,
    );
    // b started before t1 but had not ended, so its request did not exist yet
    expect(tool(t.items, "web_search", 0)).toMatchObject({ caller: "gpt-4o", detail: { callerSpanId: "a" } });
    expect(tool(t.items, "web_search", 1)).toMatchObject({ caller: "claude-sonnet-5-5", detail: { callerSpanId: "b" } });
    expect(t.steps.steps.find((s) => s.key === "a")?.target).toBe("tool:t1");
    // a call that ended less than a millisecond after the tool started (a fractional duration
    // against whole-millisecond starts) had ended
    const touching = toChatTurn(
      turn({
        spans: [
          timed(0, 1000.4, { type: "GENERATION", model_id: "gpt-4o", output: asks(["search_orders", "c1"]) }),
          timed(1000, 200, { type: "TOOL", name: "search_orders" }),
        ],
      }),
      1,
    );
    expect(tool(touching.items, "search_orders")).toMatchObject({ caller: "gpt-4o" });
  });

  it("is never a model call with no end time, even by call id", () => {
    const spans = (parent: string) => [
      timed(0, null, { span_id: "g1", type: "GENERATION", model_id: "gpt-4o", output: asks(["search_orders", "c1"]) }),
      timed(300, 100, { type: "TOOL", name: "search_orders", parent_span_id: parent, metadata: { "tracely.tool_call.id": "c1" } }),
    ];
    expect(tool(toChatTurn(turn({ spans: spans("") }), 1).items, "search_orders")).toMatchObject({ caller: "", detail: { callerSpanId: "" } });
    // the tool ran inside it: that is still on record
    expect(tool(toChatTurn(turn({ spans: spans("g1") }), 1).items, "search_orders")).toMatchObject({ caller: "gpt-4o" });
  });

  it("lets one request answer one run: a retry that plain code made names nobody", () => {
    const t = toChatTurn(
      turn({
        spans: [
          timed(0, 300, { span_id: "g1", type: "GENERATION", model_id: "gpt-4o", output: asks(["charge_card", "c1"]) }),
          timed(300, 200, { type: "TOOL", name: "charge_card", level: "ERROR", status_message: "card declined" }),
          timed(600, 500, { span_id: "retry", type: "CHAIN" }),
          timed(650, 200, { type: "TOOL", name: "charge_card", parent_span_id: "retry" }),
        ],
      }),
      1,
    );
    expect(tool(t.items, "charge_card", 0)).toMatchObject({ caller: "gpt-4o", detail: { callerSpanId: "g1" } });
    expect(tool(t.items, "charge_card", 1)).toMatchObject({ caller: "", detail: { callerSpanId: "" } });
    // two requests answer two runs
    const twice = toChatTurn(
      turn({
        spans: [
          timed(0, 300, { type: "GENERATION", model_id: "gpt-4o", output: asks(["charge_card", "c1"], ["charge_card", "c2"]) }),
          timed(300, 200, { type: "TOOL", name: "charge_card" }),
          timed(300, 200, { type: "TOOL", name: "charge_card" }),
        ],
      }),
      1,
    );
    expect(tool(twice.items, "charge_card", 0)).toMatchObject({ caller: "gpt-4o" });
    expect(tool(twice.items, "charge_card", 1)).toMatchObject({ caller: "gpt-4o" });
    // a run that names its request by id keeps it, even when a run without an id started first
    const byId = toChatTurn(
      turn({
        spans: [
          timed(0, 300, { type: "GENERATION", model_id: "gpt-4o", output: asks(["charge_card", "c1"]) }),
          timed(300, 200, { type: "TOOL", name: "charge_card" }),
          timed(310, 200, { type: "TOOL", name: "charge_card", metadata: { "tracely.tool_call.id": "c1" } }),
        ],
      }),
      1,
    );
    expect(tool(byId.items, "charge_card", 0)).toMatchObject({ caller: "" });
    expect(tool(byId.items, "charge_card", 1)).toMatchObject({ caller: "gpt-4o" });
  });

  it("gives every run that carries a request's call id that request", () => {
    const id = { "tracely.tool_call.id": "c1" };
    const t = toChatTurn(
      turn({
        spans: [
          timed(0, 300, { span_id: "g1", type: "GENERATION", model_id: "gpt-4o", output: asks(["charge_card", "c1"]) }),
          // a framework's retry under the same id
          timed(300, 200, { type: "TOOL", name: "charge_card", level: "ERROR", metadata: id }),
          timed(600, 200, { span_id: "retry", type: "CHAIN" }),
          timed(620, 150, { type: "TOOL", name: "charge_card", parent_span_id: "retry", metadata: id }),
          // a tool recorded twice: the framework's TOOL span around the SDK's
          timed(900, 200, { span_id: "outer", type: "TOOL", name: "charge_card", metadata: id }),
          timed(910, 180, { type: "TOOL", name: "charge_card", parent_span_id: "outer", metadata: id }),
        ],
      }),
      1,
    );
    for (const nth of [0, 1, 2, 3]) {
      expect(tool(t.items, "charge_card", nth)).toMatchObject({ caller: "gpt-4o", detail: { callerSpanId: "g1" } });
    }
  });

  it("names one caller for tools called in parallel", () => {
    const t = toChatTurn(
      turn({
        spans: [
          timed(0, 500, { type: "GENERATION", model_id: "gpt-4o", output: asks(["search_orders", "c1"], ["get_weather", "c2"]) }),
          timed(500, 1000, { type: "TOOL", name: "search_orders" }),
          timed(500, 800, { type: "TOOL", name: "get_weather" }),
        ],
      }),
      1,
    );
    expect(tool(t.items, "search_orders")).toMatchObject({ caller: "gpt-4o", latencyMs: 1000 });
    expect(tool(t.items, "get_weather")).toMatchObject({ caller: "gpt-4o", latencyMs: 800 });
  });

  it("does not climb past the tool's parent to find a model", () => {
    const t = toChatTurn(
      turn({
        spans: [
          timed(0, 900, { span_id: "g1", type: "GENERATION", model_id: "gpt-4o" }),
          timed(50, 800, { span_id: "chain", type: "CHAIN", parent_span_id: "g1" }),
          timed(100, 200, { type: "TOOL", name: "search_orders", parent_span_id: "chain" }),
        ],
      }),
      1,
    );
    expect(tool(t.items, "search_orders")).toMatchObject({ caller: "" });
  });

  it("falls back to a model call the tool ran inside", () => {
    const t = toChatTurn(
      turn({
        spans: [
          timed(0, 900, { span_id: "g1", type: "GENERATION", model_id: "gpt-4o" }), // its output was not captured
          timed(100, 200, { type: "TOOL", name: "search_orders", parent_span_id: "g1" }),
        ],
      }),
      1,
    );
    expect(tool(t.items, "search_orders")).toMatchObject({ caller: "gpt-4o" });
  });

  it("names nobody when no model call asked: plain code ran the tool", () => {
    const t = toChatTurn(
      turn({
        spans: [
          timed(0, 200, { type: "TOOL", name: "retrieve_docs" }), // before any model call
          timed(200, 600, { type: "GENERATION", model_id: "gpt-4o", output: "It is out for delivery." }),
        ],
      }),
      1,
    );
    expect(tool(t.items, "retrieve_docs")).toMatchObject({ caller: "", detail: { callerSpanId: "" } });
    // …and a model call that asked for it but recorded no model names nobody either
    const anon = toChatTurn(
      turn({ spans: [timed(0, 200, { type: "GENERATION", output: asks(["search_orders", "c1"]) }), timed(200, 100, { type: "TOOL", name: "search_orders" })] }),
      1,
    );
    expect(tool(anon.items, "search_orders")).toMatchObject({ caller: "" });
  });

  it("keys a call that has no id by its position, never by its arguments", () => {
    const noId = JSON.stringify({ role: "assistant", content: "", tool_calls: [{ function: { name: "lookup_order", arguments: '{"note":"a long, spaced value"}' } }] });
    const t = toChatTurn(turn({ output: noId, spans: [timed(0, 400, { type: "GENERATION", model_id: "gpt-4o", output: noId })] }), 1);
    expect(tool(t.items, "lookup_order").key).toMatch(/^call:n\d+$/);
    expect(t.items.filter((i) => i.kind === "tool")).toHaveLength(1); // still deduplicated
  });

  it("a call with no TOOL span has a caller and no duration", () => {
    const t = toChatTurn(
      turn({
        output: asks(["lookup_order", "c1"]),
        spans: [timed(0, 400, { span_id: "g1", type: "GENERATION", model_id: "gpt-4o", output: asks(["lookup_order", "c1"]) })],
      }),
      1,
    );
    expect(tool(t.items, "lookup_order")).toMatchObject({ caller: "gpt-4o", latencyMs: null, detail: { callerSpanId: "g1" } });
  });
});

describe("the steps of a turn", () => {
  const sequential = () =>
    turn({
      latency_ms: 3000,
      output: "Your refund is on its way.",
      spans: [
        timed(0, 1000, { span_id: "g1", type: "GENERATION", model_id: "gpt-4o-mini", tokens: 90, cost: 0.0001, output: asks(["get_refund", "c1"]) }),
        timed(1000, 500, { span_id: "t1", type: "TOOL", name: "get_refund" }),
        timed(1600, 1200, { span_id: "g2", type: "GENERATION", model_id: "claude-sonnet-5-5", output: "Your refund is on its way." }),
      ],
    });

  it("lists model calls and tools in order, with what each took and its share of the turn", () => {
    const { steps, totalMs, collapsed } = toChatTurn(sequential(), 1).steps;
    expect(totalMs).toBe(3000);
    expect(collapsed).toBe(false);
    expect(steps.map((s) => [s.kind, s.name, s.ms])).toEqual([
      ["model", "gpt-4o-mini", 1000],
      ["tool", "get_refund", 500],
      ["model", "claude-sonnet-5-5", 1200],
    ]);
    expect(steps[1].offset).toBeCloseTo(1000 / 3000, 5);
    expect(steps[1].share).toBeCloseTo(500 / 3000, 5);
    expect(steps.map((s) => s.slowest)).toEqual([false, false, true]);
    expect(steps[0].detail).toEqual({ spanId: "g1", tokens: 90, cost: 0.0001 });
  });

  it("shows the time no step covers as other, and where it lies", () => {
    const { otherMs, gaps } = toChatTurn(sequential(), 1).steps;
    expect(otherMs).toBe(300); // 3000 − (1000 + 500 + 1200)
    expect(gaps).toHaveLength(2); // between the tool and the second model call, and after it
    expect(gaps[0].offset).toBeCloseTo(1500 / 3000, 5);
    expect(gaps[0].share).toBeCloseTo(100 / 3000, 5);
    expect(gaps[1].share).toBeCloseTo(200 / 3000, 5);
  });

  it("points each step at what it produced", () => {
    const t = toChatTurn(sequential(), 1);
    expect(t.steps.steps.map((s) => s.target)).toEqual(["tool:t1", "tool:t1", "assistant:trace-1"]);
    // every target is a key of an item in the turn
    const keys = t.items.map((i) => i.key);
    for (const s of t.steps.steps) expect(keys).toContain(s.target);
  });

  it("counts parallel tools once: steps plus other never exceed the turn", () => {
    const t = toChatTurn(
      turn({
        latency_ms: 2000,
        spans: [
          timed(0, 500, { type: "GENERATION", model_id: "gpt-4o", output: asks(["search_orders", "c1"], ["get_weather", "c2"]) }),
          timed(500, 1000, { type: "TOOL", name: "search_orders" }),
          timed(500, 800, { type: "TOOL", name: "get_weather" }),
          timed(1500, 500, { type: "GENERATION", model_id: "gpt-4o", output: "It is out for delivery." }),
        ],
      }),
      1,
    );
    const { steps, totalMs, otherMs, gaps } = t.steps;
    const sum = steps.reduce((a, s) => a + (s.ms ?? 0), 0);
    expect(sum).toBe(2800); // more than the 2000 the turn took
    expect(totalMs).toBe(2000);
    expect(otherMs).toBe(0); // the overlap is not "negative other", and not double-counted
    expect(gaps).toEqual([]);
    // the two tools start at the same place and no bar runs past the end of the turn
    expect(steps[1].offset).toBe(steps[2].offset);
    for (const s of steps) expect(s.offset + s.share).toBeLessThanOrEqual(1);
    expect(steps.map((s) => s.slowest)).toEqual([false, true, false, false]);
  });

  it("marks the slowest by the time a step spent itself, not by what it contains", () => {
    // a tool that hands over to a sub-agent: 2000 ms in all, 1800 of them the agent's model call
    const end = (ms: number) => new Date(T0 + ms).toISOString();
    const { steps } = toChatTurn(
      turn({
        latency_ms: 2500,
        spans: [
          timed(0, 300, { span_id: "g1", type: "GENERATION", model_id: "gpt-4o", output: asks(["delegate", "c1"]) }),
          timed(300, 2000, { span_id: "t1", type: "TOOL", name: "delegate", end_time: end(2300) }),
          timed(400, 1800, { span_id: "g2", type: "GENERATION", model_id: "claude-sonnet-5-5", parent_span_id: "t1", end_time: end(2200) }),
        ],
      }),
      1,
    ).steps;
    expect(steps.map((s) => [s.name, s.ms, s.slowest])).toEqual([
      ["gpt-4o", 300, false],
      ["delegate", 2000, false], // its own duration is still shown whole
      ["claude-sonnet-5-5", 1800, true],
    ]);
  });

  it("counts a step's own instrumented work as its own time", () => {
    // the tool's vector query is a child span, not a step: it is the tool's work
    const end = (ms: number) => new Date(T0 + ms).toISOString();
    const { steps } = toChatTurn(
      turn({
        latency_ms: 4200,
        spans: [
          timed(0, 800, { type: "GENERATION", model_id: "gpt-4o", output: asks(["search_docs", "c1"]) }),
          timed(800, 3000, { span_id: "t1", type: "TOOL", name: "search_docs", end_time: end(3800) }),
          timed(820, 2950, { type: "RETRIEVER", name: "vector_query", parent_span_id: "t1", end_time: end(3770) }),
          timed(3800, 400, { type: "GENERATION", model_id: "gpt-4o", output: "Here is what the docs say." }),
        ],
      }),
      1,
    ).steps;
    expect(steps.map((s) => [s.name, s.slowest])).toEqual([
      ["gpt-4o", false],
      ["search_docs", true],
      ["gpt-4o", false],
    ]);
  });

  it("leaves out a sub-agent's model call even when other spans sit between it and the tool", () => {
    const end = (ms: number) => new Date(T0 + ms).toISOString();
    const { steps } = toChatTurn(
      turn({
        latency_ms: 2500,
        spans: [
          timed(0, 300, { type: "GENERATION", model_id: "gpt-4o", output: asks(["delegate", "c1"]) }),
          timed(300, 2000, { span_id: "t1", type: "TOOL", name: "delegate", end_time: end(2300) }),
          timed(350, 1900, { span_id: "agent", type: "AGENT", parent_span_id: "t1", end_time: end(2250) }),
          timed(400, 1800, { type: "GENERATION", model_id: "claude-sonnet-5-5", parent_span_id: "agent", end_time: end(2200) }),
        ],
      }),
      1,
    ).steps;
    expect(steps.map((s) => [s.name, s.slowest])).toEqual([
      ["gpt-4o", false],
      ["delegate", false],
      ["claude-sonnet-5-5", true],
    ]);
  });

  it("shows no other row for a rounding residue", () => {
    // span durations are fractional, starts are whole milliseconds
    const { otherMs, gaps } = toChatTurn(
      turn({
        latency_ms: 0,
        spans: [
          timed(0, 1000.4, { type: "GENERATION", model_id: "gpt-4o", output: asks(["search_orders", "c1"]) }),
          timed(1000, 499.7000000000001, { type: "TOOL", name: "search_orders" }),
          timed(1500, 300.2, { type: "GENERATION", model_id: "gpt-4o" }),
        ],
      }),
      1,
    ).steps;
    expect(gaps).toEqual([]);
    expect(otherMs).toBe(0);
  });

  it("never draws a turn shorter than its steps", () => {
    // the turn's own latency is missing; the steps still span 1500 ms
    const { totalMs, steps } = toChatTurn(
      turn({ latency_ms: 0, spans: [timed(0, 1000, { type: "GENERATION", model_id: "gpt-4o" }), timed(1000, 500, { type: "TOOL", name: "search_orders" })] }),
      1,
    ).steps;
    expect(totalMs).toBe(1500);
    expect(steps[0].share + steps[1].share).toBeCloseTo(1, 5);
  });

  it("lists a step with no end time, without a duration or a bar", () => {
    const { steps, otherMs } = toChatTurn(
      turn({
        latency_ms: 2000,
        spans: [
          timed(0, 1000, { type: "GENERATION", model_id: "gpt-4o", output: asks(["search_orders", "c1"]) }),
          timed(1000, null, { type: "TOOL", name: "search_orders" }),
        ],
      }),
      1,
    ).steps;
    expect(steps[1]).toMatchObject({ name: "search_orders", ms: null, share: 0, slowest: false });
    expect(steps[0].slowest).toBe(false); // one measured step: nothing to be slower than
    expect(otherMs).toBe(1000); // its time is unaccounted for, not claimed
  });

  it("marks a failed step", () => {
    const { steps } = toChatTurn(
      turn({
        spans: [
          timed(0, 300, { type: "GENERATION", model_id: "gpt-4o", output: asks(["charge_card", "c1"]) }),
          timed(300, 200, { type: "TOOL", name: "charge_card", level: "ERROR", status_message: "card declined" }),
        ],
      }),
      1,
    ).steps;
    expect(steps.map((s) => s.failed)).toEqual([false, true]);
  });

  it("goes by the span's name when a model call recorded no model", () => {
    const { steps } = toChatTurn(
      turn({ spans: [timed(0, 300, { type: "GENERATION", name: "ChatOpenAI" }), timed(300, 200, { type: "TOOL", name: "search_orders" })] }),
      1,
    ).steps;
    expect(steps[0]).toMatchObject({ kind: "model", name: "ChatOpenAI" });
  });

  it("has no strip for a turn of one step or none", () => {
    expect(toChatTurn(turn(), 1).steps.steps).toEqual([]);
    const one = turn({ spans: [timed(0, 500, { type: "GENERATION", model_id: "gpt-4o" }), timed(0, 600, { type: "AGENT" })] });
    expect(toChatTurn(one, 1).steps.steps).toEqual([]);
    expect(turnSteps(one, []).steps).toEqual([]);
  });

  it("opens as a summary line when a turn has many steps", () => {
    const many = (n: number) =>
      turn({ spans: Array.from({ length: n }, (_, i) => timed(i * 100, 100, { type: i % 2 ? "TOOL" : "GENERATION", name: `step_${i}`, model_id: i % 2 ? "" : "gpt-4o" })) });
    expect(toChatTurn(many(STEPS_OPEN_MAX), 1).steps.collapsed).toBe(false);
    expect(toChatTurn(many(STEPS_OPEN_MAX + 1), 1).steps.collapsed).toBe(true);
  });

  it("steps through model calls when the tools left no span, pointing at the call they asked for", () => {
    const t = toChatTurn(
      turn({
        output: "Shipped.",
        spans: [
          timed(0, 400, { span_id: "g1", type: "GENERATION", model_id: "gpt-4o", output: asks(["lookup_order", "c1"]) }),
          timed(500, 600, { span_id: "g2", type: "GENERATION", model_id: "gpt-4o", output: "Shipped." }),
        ],
      }),
      1,
    );
    expect(t.steps.steps.map((s) => s.target)).toEqual(["call:c1", "assistant:trace-1"]);
  });
});

describe("the verdict, in plain words", () => {
  it("says what failed and why", () => {
    const v = turnVerdict(
      turn({
        verdict: "FAIL",
        failing: 1,
        scores: [
          score(),
          score({ name: "Follows refund policy", verdict: "FAIL", value: 0, comment: " Promised a refund past the 30-day window. " }),
          score({ name: "Tone", verdict: "SKIP" }),
        ],
      }),
    );
    expect(v.tone).toBe("fail");
    expect(v.headline).toBe("Failed 1 of 2 checks"); // a skipped check graded nothing
    expect(v.failed).toEqual([{ name: "Follows refund policy", why: "Promised a refund past the 30-day window.", value: "" }]);
    expect(v.passed.map((c) => c.name)).toEqual(["Answers the question"]);
  });

  it("says how many checks passed", () => {
    expect(turnVerdict(turn({ verdict: "PASS", scores: [score(), score({ name: "Tone" })] })).headline).toBe("Passed all 2 checks");
    expect(turnVerdict(turn({ verdict: "PASS", scores: [score()] })).headline).toBe("Passed its check");
    expect(turnVerdict(turn({ verdict: "PASS" })).headline).toBe("Passed its checks");
  });

  it("follows the backend's verdict: a FAIL the policy did not count is advisory", () => {
    const v = turnVerdict(turn({ verdict: "PASS", scores: [score(), score({ name: "Brand voice", verdict: "FAIL", comment: "Too casual." })] }));
    expect(v.tone).toBe("pass");
    expect(v.headline).toBe("Passed 1 check");
    expect(v.failed).toEqual([]);
    expect(v.advisory.map((c) => c.name)).toEqual(["Brand voice"]);
  });

  it("reports an errored step beside the verdict, never as the verdict", () => {
    const boom = span({ name: "charge_card", level: "ERROR", status_message: "card declined" });
    // a single trace sets `failing` for an errored step; no check failed, so nothing is "failed"
    const ungraded = turnVerdict(turn({ failing: 1, spans: [boom] }));
    expect(ungraded).toMatchObject({ tone: "none", error: "card declined" });
    // the tool failed, the agent recovered, the checks passed: that is a pass
    const recovered = turnVerdict(turn({ failing: 1, verdict: "PASS", scores: [score()], spans: [boom] }));
    expect(recovered).toMatchObject({ tone: "pass", headline: "Passed its check", error: "card declined" });
    const unnamed = turnVerdict(turn({ failing: 1, spans: [span({ name: "charge_card", level: "ERROR" })] }));
    expect(unnamed.error).toContain("charge_card");
  });

  it("reads a conversation turn's `failing` flag as a failed check", () => {
    // /api/sessions sets it from the same non-advisory policy, with no ERROR span involved
    expect(turnVerdict(turn({ failing: 1 }))).toMatchObject({ tone: "fail", headline: "Failed its checks" });
  });

  it("is silent when nothing graded the turn", () => {
    expect(turnVerdict(turn()).tone).toBe("none");
  });

  it("keeps conversation-level checks out of the turn and words them once, for the whole thread", () => {
    const whole = score({ name: "Resolved the issue", evaluation_level: "CONVERSATION", verdict: "FAIL", comment: "Never confirmed." });
    expect(turnVerdict(turn({ scores: [whole] })).tone).toBe("none");
    expect(conversationVerdict([whole])).toMatchObject({ tone: "fail", headline: "The conversation failed 1 of 1 check" });
    expect(conversationVerdict([score({ evaluation_level: "CONVERSATION" })]).headline).toBe("The conversation passed its check");
    expect(conversationVerdict([]).tone).toBe("none");
  });
});

describe("a conversation", () => {
  it("numbers its turns and sums them up", () => {
    const chat = toChat([
      turn({ trace_id: "a", verdict: "PASS", scores: [score()] }),
      turn({ trace_id: "b", verdict: "FAIL", scores: [score({ verdict: "FAIL" })] }),
      turn({ trace_id: "c" }),
    ]);
    expect(chat.map((t) => t.n)).toEqual([1, 2, 3]);
    expect(chatSummary(chat)).toBe("3 turns · 1 failed · 1 passed · 1 not checked");
    expect(chatSummary(toChat([turn()]))).toBe("1 turn");
  });

  it("counts an errored turn as an error, not as a failure", () => {
    const chat = toChat([
      turn({ trace_id: "a", verdict: "PASS", scores: [score()], failing: 1, spans: [span({ level: "ERROR", status_message: "timeout" })] }),
      turn({ trace_id: "b", verdict: "PASS", scores: [score()] }),
    ]);
    expect(chatSummary(chat)).toBe("2 turns · 2 passed · 1 with an error");
  });
});

describe("long messages", () => {
  it("leaves a short message whole", () => {
    expect(clampText("hello\nthere")).toEqual({ head: "hello\nthere", hidden: 0 });
    expect(clampText("x".repeat(LONG_CHARS)).hidden).toBe(0);
  });

  it("collapses a long one, ending on a word", () => {
    const long = "word ".repeat(400).trim();
    const { head, hidden } = clampText(long);
    expect(head.length).toBeLessThanOrEqual(600);
    expect(head.endsWith("word")).toBe(true);
    expect(head.length + hidden).toBe(long.length);
  });

  it("collapses many short lines too", () => {
    const lines = Array.from({ length: 40 }, (_, i) => `line ${i}`).join("\n");
    const { head, hidden } = clampText(lines);
    expect(head.split("\n")).toHaveLength(10);
    expect(hidden).toBeGreaterThan(0);
  });
});
