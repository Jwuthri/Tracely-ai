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
  toParts,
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
    // the details behind "Show details": the model call that wrote the reply
    expect(t.items[2]).toMatchObject({ detail: { model: "gpt-4o", tokens: 80 } });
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
