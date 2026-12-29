import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

// These tests are about WHICH view shows, not about the detailed view itself: the table fetches
// evaluator columns and needs the router, so it is stood in for.
vi.mock("@/app/components/TraceTable", async () => {
  const { createElement } = await import("react");
  return { TraceTable: () => createElement("div", { "data-testid": "detailed-table" }) };
});
vi.mock("@/app/components/Waterfall", async () => {
  const { createElement } = await import("react");
  return { Waterfall: () => createElement("div", { "data-testid": "timeline" }) };
});

import type { ConvNode, EvalScore, FullTurn, SpanOut } from "@/app/lib/api";
import { MODE_KEY } from "@/app/lib/traceViewMode";
import { ConversationView } from "@/app/components/chat-view/ConversationView";
import { SingleTraceView } from "@/app/components/SingleTraceView";

function span(over: Partial<SpanOut>): SpanOut {
  return {
    span_id: "span-1", parent_span_id: "", name: "step", type: "CHAIN", level: "DEFAULT",
    status_message: "", start_time: "2026-06-14T10:00:00Z", end_time: "2026-06-14T10:00:01Z",
    latency_ms: 1000, agent_id: "", agent_run_id: "", turn_id: "", step_name: "", model_id: "",
    tokens: 0, cost: 0, metadata: {}, input: null, output: null, ...over,
  };
}

const SPANS: SpanOut[] = [
  span({ span_id: "tool-1", type: "TOOL", name: "search_orders", input: '{"order_id":"ORD-4471"}', output: '{"status":"out for delivery"}', start_time: "2026-06-14T10:00:01Z" }),
  span({ span_id: "gen-1", type: "GENERATION", model_id: "gpt-4o", tokens: 80, output: "It is out for delivery.", start_time: "2026-06-14T10:00:02Z" }),
];

function turn(over: Partial<FullTurn> = {}): FullTurn {
  return {
    trace_id: "trace-1", input: "Where is my order ORD-4471?", output: "It is out for delivery.",
    tokens: 120, cost: 0, latency_ms: 900, ts: "2026-06-14T10:00:00Z", failing: 0, scores: [],
    verdict: null, spans: SPANS, ...over,
  };
}

function conv(turns: FullTurn[]): ConvNode {
  return {
    thread: "thread-1", turns: turns.length, first_input: turns[0]?.input ?? null,
    last_output: turns[turns.length - 1]?.output ?? null, tokens: 120, cost: 0,
    first_ts: "2026-06-14T10:00:00Z", last_ts: "2026-06-14T10:00:05Z", last_trace_id: "trace-1",
    failing: 0, turnsData: turns,
  };
}

const FAIL: EvalScore = {
  name: "Follows refund policy", evaluation_level: "TRACE", observation_id: null, value: 0,
  verdict: "FAIL", comment: "Promised a refund past the 30-day window.", data_type: "BOOLEAN",
};

describe("ConversationView", () => {
  it("renders Markdown tables in assistant messages", () => {
    const output = "| Vendor | Cost |\n|---|---|\n| A | **$1,500/mo** |";
    const turns = [turn({ output, spans: [] })];
    render(<ConversationView conv={conv(turns)} turns={turns} onOpenDetailed={() => {}} />);
    const table = within(screen.getByRole("table"));
    expect(table.getByRole("columnheader", { name: "Vendor" })).toBeInTheDocument();
    expect(table.getByRole("cell", { name: "$1,500/mo" }).querySelector("strong")).toBeTruthy();
  });

  it("shows the messages, and a tool call as one line that opens", () => {
    const turns = [turn()];
    render(<ConversationView conv={conv(turns)} turns={turns} onOpenDetailed={() => {}} />);
    expect(screen.getByText("Where is my order ORD-4471?")).toBeInTheDocument();
    expect(screen.getByText("It is out for delivery.")).toBeInTheDocument();

    // `expanded` tells the tool line from the Steps row for the same tool, which does not open
    const line = screen.getByRole("button", { name: /search_orders/, expanded: false });
    expect(line).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("Arguments")).toBeNull();
    fireEvent.click(line);
    expect(screen.getByText("Arguments")).toBeInTheDocument();
    expect(screen.getByText(/"order_id"/)).toBeInTheDocument();
    expect(screen.getByText("Result")).toBeInTheDocument();
  });

  it("hides ids, token counts and cost until asked, then links each turn to the detailed view", () => {
    const onOpenDetailed = vi.fn();
    const turns = [turn()];
    render(<ConversationView conv={conv(turns)} turns={turns} onOpenDetailed={onOpenDetailed} />);
    expect(screen.queryByText(/tokens/)).toBeNull();
    expect(screen.queryByText("[span]")).toBeNull(); // the copy-id chips

    fireEvent.click(screen.getByRole("button", { name: "Show details" }));
    expect(screen.getAllByText(/tokens/).length).toBeGreaterThan(0);
    expect(screen.getAllByText("[span]").length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: /Open this turn in the detailed view/ }));
    expect(onOpenDetailed).toHaveBeenCalledWith("trace-1");
  });

  it("words a failed turn: what failed, and why", () => {
    const turns = [turn({ verdict: "FAIL", failing: 1, scores: [FAIL] })];
    render(<ConversationView conv={conv(turns)} turns={turns} onOpenDetailed={() => {}} />);
    expect(screen.getByText("Failed its check")).toBeInTheDocument();
    expect(screen.getByText("Follows refund policy")).toBeInTheDocument();
    expect(screen.getByText("Promised a refund past the 30-day window.")).toBeInTheDocument();
  });

  it("collapses a very long message until it is opened", () => {
    const long = "word ".repeat(400).trim();
    const turns = [turn({ output: long })];
    render(<ConversationView conv={conv(turns)} turns={turns} onOpenDetailed={() => {}} />);
    expect(screen.queryByText(long)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Show all/ }));
    expect(screen.getByText(long)).toBeInTheDocument();
  });

  it("does not break on a turn with spans and no messages", () => {
    const turns = [turn({ input: null, output: null, spans: [span({})] })];
    render(<ConversationView conv={conv(turns)} turns={turns} onOpenDetailed={() => {}} />);
    expect(screen.getByText(/recorded 1 step and no chat messages/)).toBeInTheDocument();
  });

  it("says so when the run is one of Tracely's own", () => {
    const turns = [turn({ spans: [span({ type: "GENERATION", metadata: { "tracely.internal.kind": "eval" } })] })];
    render(<ConversationView conv={conv(turns)} turns={turns} onOpenDetailed={() => {}} />);
    expect(screen.getByText(/one of Tracely's own runs: an evaluator/)).toBeInTheDocument();
    expect(screen.getByText("Input")).toBeInTheDocument(); // not "User": nobody was talking
  });
});

describe("who answered, who called, how long each step took", () => {
  const T0 = Date.UTC(2026, 5, 14, 10, 0, 0);
  const at = (startMs: number, ms: number | null, over: Partial<SpanOut>) =>
    span({ start_time: new Date(T0 + startMs).toISOString(), end_time: null, latency_ms: ms, ...over });
  const asksFor = (name: string) =>
    JSON.stringify({ role: "assistant", content: "", tool_calls: [{ id: "c1", type: "function", function: { name, arguments: "{}" } }] });
  // one model asks for a tool, another writes the reply
  const TWO_MODELS: SpanOut[] = [
    at(0, 500, { span_id: "g1", type: "GENERATION", model_id: "gpt-4o-mini", output: asksFor("search_orders") }),
    at(500, 1000, { span_id: "t1", type: "TOOL", name: "search_orders", input: '{"order_id":"ORD-4471"}', output: '{"status":"out for delivery"}' }),
    at(1600, 1200, { span_id: "g2", type: "GENERATION", model_id: "claude-sonnet-5-5", tokens: 210, cost: 0.002, output: "It is out for delivery." }),
  ];
  const show = (spans: SpanOut[], over: Partial<FullTurn> = {}) => {
    const turns = [turn({ spans, latency_ms: 3000, ...over })];
    render(<ConversationView conv={conv(turns)} turns={turns} onOpenDetailed={() => {}} />);
  };
  const steps = () => screen.getByRole("region", { name: "Steps of turn 1" });

  it("names the model on the reply and its duration, without Show details", () => {
    show(TWO_MODELS);
    const reply = within(document.getElementById("chat-trace-1-assistant:trace-1")!);
    expect(reply.getByText("claude-sonnet-5-5")).toBeInTheDocument();
    expect(reply.getByText("1.20s")).toBeInTheDocument();
    expect(reply.queryByText(/tokens/)).toBeNull(); // tokens and cost stay behind Show details
    // the user did not come from a model and took no time
    const user = within(document.getElementById("chat-trace-1-user:trace-1")!);
    expect(user.queryByText(/\d(ms|s)$/)).toBeNull();
  });

  it("says which model called a tool, and how long the tool took", () => {
    show(TWO_MODELS);
    const line = screen.getByRole("button", { name: /search_orders/, expanded: false });
    expect(line.textContent).toMatch(/gpt-4o-mini\s*called\s*search_orders/);
    expect(within(line).getByText("1.00s")).toBeInTheDocument();
  });

  it("keeps 'called <tool>' when no model call on record asked for it", () => {
    show(SPANS); // the tool ran before the only model call, which did not ask for it
    const line = screen.getByRole("button", { name: /search_orders/, expanded: false });
    expect(line.textContent).toMatch(/^called\s*search_orders/);
  });

  it("shows no model chip when the trace recorded none", () => {
    show([at(0, 400, { type: "GENERATION", output: "It is out for delivery." })]);
    const reply = document.getElementById("chat-trace-1-assistant:trace-1")!;
    expect(reply.textContent).toMatch(/^Assistant\s*400ms/); // a duration, and no model before it
  });

  it("lists the steps in order with their durations as text, and marks the slowest", () => {
    show(TWO_MODELS);
    const rows = within(steps()).getAllByRole("listitem");
    expect(rows.map((r) => r.textContent?.replace(/\s+/g, " ").trim())).toEqual([
      expect.stringMatching(/^model\s*gpt-4o-mini\s*500ms$/),
      expect.stringMatching(/^tool\s*search_orders\s*1\.00s$/),
      expect.stringMatching(/^model\s*claude-sonnet-5-5\s*1\.20s · slowest$/),
      expect.stringMatching(/^other\s*300ms$/), // 3000 − (500 + 1000 + 1200)
    ]);
    // the bars repeat the durations: decoration, hidden from assistive tech
    const bars = steps().querySelectorAll("[aria-hidden]");
    expect(bars).toHaveLength(4);
  });

  it("keeps per-step tokens, cost and ids behind Show details", () => {
    show(TWO_MODELS);
    expect(within(steps()).queryByText(/tokens/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show details" }));
    expect(within(steps()).getByText("210 tokens")).toBeInTheDocument();
    expect(within(steps()).getByText(/\$0\.002/)).toBeInTheDocument();
    expect(within(steps()).getAllByText("[span]")).toHaveLength(3);
  });

  it("scrolls to the tool line when its step is clicked", () => {
    const scroll = vi.spyOn(Element.prototype, "scrollIntoView");
    show(TWO_MODELS);
    fireEvent.click(within(steps()).getByTitle("Go to this tool call"));
    expect(scroll).toHaveBeenCalled();
    expect(document.getElementById("chat-trace-1-tool:t1")).toHaveAttribute("data-flash");
    // the model call that wrote the reply goes to the reply
    fireEvent.click(within(steps()).getAllByTitle("Go to what this model call produced")[1]);
    expect(document.getElementById("chat-trace-1-assistant:trace-1")).toHaveAttribute("data-flash");
    scroll.mockRestore();
  });

  it("opens a turn of many steps as one summary line", () => {
    const many = Array.from({ length: 8 }, (_, i) =>
      at(i * 100, i === 3 ? 400 : 100, i % 2 ? { span_id: `t${i}`, type: "TOOL", name: `tool_${i}` } : { span_id: `g${i}`, type: "GENERATION", model_id: "gpt-4o" }));
    show(many);
    expect(steps().textContent).toMatch(/8 steps/);
    expect(steps().textContent).toMatch(/slowest:\s*tool_3\s*400ms/);
    expect(within(steps()).queryAllByRole("listitem")).toHaveLength(0);
    fireEvent.click(within(steps()).getByRole("button", { name: "Show steps" }));
    expect(within(steps()).getAllByRole("listitem").length).toBeGreaterThanOrEqual(8);
  });

  it("shows no strip for a turn of one step", () => {
    show([at(0, 400, { type: "GENERATION", model_id: "gpt-4o", output: "It is out for delivery." })]);
    expect(screen.queryByRole("region", { name: /Steps of turn/ })).toBeNull();
  });

  it("says so in words when a step failed or never ended", () => {
    show([
      at(0, 300, { span_id: "g1", type: "GENERATION", model_id: "gpt-4o", output: asksFor("charge_card") }),
      at(300, 200, { span_id: "t1", type: "TOOL", name: "charge_card", level: "ERROR", status_message: "card declined" }),
      at(500, null, { span_id: "g2", type: "GENERATION", model_id: "gpt-4o", output: "It is out for delivery." }),
    ]);
    expect(within(steps()).getByText(/· failed/)).toBeInTheDocument();
    expect(within(steps()).getByText(/no duration/)).toBeInTheDocument();
  });

  it("keeps Input and Output on one of Tracely's own runs, with the model", () => {
    show([at(0, 700, { type: "GENERATION", model_id: "gpt-4o", output: "It is out for delivery.", metadata: { "tracely.internal.kind": "eval" } })]);
    const reply = document.getElementById("chat-trace-1-assistant:trace-1")!;
    expect(reply.textContent).toMatch(/^Output\s*gpt-4o\s*700ms/);
  });
});

describe("the Conversation | Detailed switch", () => {
  const turns = [turn()];
  const view = (urlView?: string) =>
    render(<SingleTraceView conv={conv(turns)} spans={SPANS} verdict={null} urlView={urlView} />);

  beforeEach(() => {
    localStorage.clear();
    window.history.replaceState(null, "", "/traces/trace-1");
  });

  // The root layout's script pins the default on a browser's first page load; with no stored
  // choice at all the view falls back to working it out itself.
  it("opens the conversation view in a new browser, and pins that default", async () => {
    view();
    expect(await screen.findByTestId("conversation-view")).toBeInTheDocument();
    expect(screen.queryByTestId("detailed-table")).toBeNull();
    expect(localStorage.getItem(MODE_KEY)).toBe("conversation");
    expect(window.location.search).toBe("?view=conversation"); // the address is shareable as shown
  });

  it("keeps the detailed view for a browser that already used it", async () => {
    localStorage.setItem("tracely.traceView.wide", "0");
    view();
    expect(await screen.findByTestId("detailed-table")).toBeInTheDocument();
    expect(screen.queryByTestId("conversation-view")).toBeNull();
  });

  it("remembers a click, and puts it in the address", async () => {
    view();
    await screen.findByTestId("conversation-view");
    fireEvent.click(screen.getByRole("button", { name: "Detailed" }));
    expect(screen.getByTestId("detailed-table")).toBeInTheDocument();
    expect(localStorage.getItem(MODE_KEY)).toBe("detailed");
    expect(window.location.search).toBe("?view=detailed");

    fireEvent.click(screen.getByRole("button", { name: /Timeline/ }));
    expect(screen.getByTestId("timeline")).toBeInTheDocument();
    expect(window.location.search).toBe("?view=timeline");
  });

  it("offers Timeline beside both views, with no Table tab, and the switch leads back out", async () => {
    view("conversation");
    expect(screen.queryByRole("button", { name: "Table" })).toBeNull();
    for (const [name, body] of [["Conversation", "conversation-view"], ["Detailed", "detailed-table"]]) {
      fireEvent.click(screen.getByRole("button", { name: /Timeline/ }));
      expect(screen.getByTestId("timeline")).toBeInTheDocument();
      expect(screen.getByRole("button", { name })).toHaveAttribute("aria-pressed", "false");
      fireEvent.click(screen.getByRole("button", { name }));
      expect(screen.getByTestId(body)).toBeInTheDocument();
      expect(screen.queryByTestId("timeline")).toBeNull();
      expect(screen.getByRole("button", { name: /Timeline/ })).toBeInTheDocument();
    }
  });

  it("lets the URL override the stored choice without replacing it", () => {
    localStorage.setItem(MODE_KEY, "conversation");
    view("detailed");
    expect(screen.getByTestId("detailed-table")).toBeInTheDocument();
    expect(localStorage.getItem(MODE_KEY)).toBe("conversation");
  });

  it("opens a turn's steps on the table, even when the timeline was the last lens", async () => {
    localStorage.setItem(MODE_KEY, "conversation");
    view("timeline");
    fireEvent.click(screen.getByRole("button", { name: "Conversation" }));
    fireEvent.click(screen.getByRole("button", { name: "Show details" }));
    fireEvent.click(screen.getByRole("button", { name: /Open this turn in the detailed view/ }));
    expect(screen.getByTestId("detailed-table")).toBeInTheDocument(); // the timeline has no turn rows
    expect(window.location.search).toBe("?view=detailed");
  });

  it("shows an errored step beside a passing verdict", () => {
    const pass: EvalScore = { ...FAIL, name: "Answers the question", verdict: "PASS", value: 1, comment: "" };
    const errored = [turn({ verdict: "PASS", failing: 1, scores: [pass], spans: [...SPANS, span({ span_id: "boom", level: "ERROR", status_message: "card declined" })] })];
    render(<ConversationView conv={conv(errored)} turns={errored} onOpenDetailed={() => {}} />);
    expect(screen.getByText("Passed its check")).toBeInTheDocument();
    expect(screen.getByText("card declined")).toBeInTheDocument();
  });

  it("opening one turn's steps is a look, not a new default", async () => {
    localStorage.setItem(MODE_KEY, "conversation");
    view();
    await screen.findByTestId("conversation-view");
    fireEvent.click(screen.getByRole("button", { name: "Show details" }));
    fireEvent.click(screen.getByRole("button", { name: /Open this turn in the detailed view/ }));
    expect(screen.getByTestId("detailed-table")).toBeInTheDocument();
    expect(localStorage.getItem(MODE_KEY)).toBe("conversation");
  });
});
