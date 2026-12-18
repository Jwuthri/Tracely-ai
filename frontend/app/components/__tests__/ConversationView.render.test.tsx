import { fireEvent, render, screen } from "@testing-library/react";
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
  it("shows the messages, and a tool call as one line that opens", () => {
    const turns = [turn()];
    render(<ConversationView conv={conv(turns)} turns={turns} onOpenDetailed={() => {}} />);
    expect(screen.getByText("Where is my order ORD-4471?")).toBeInTheDocument();
    expect(screen.getByText("It is out for delivery.")).toBeInTheDocument();

    const line = screen.getByRole("button", { name: /search_orders/ });
    expect(line).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("Arguments")).toBeNull();
    fireEvent.click(line);
    expect(screen.getByText("Arguments")).toBeInTheDocument();
    expect(screen.getByText(/"order_id"/)).toBeInTheDocument();
    expect(screen.getByText("Result")).toBeInTheDocument();
  });

  it("hides ids, timings and token counts until asked, then links each turn to the detailed view", () => {
    const onOpenDetailed = vi.fn();
    const turns = [turn()];
    render(<ConversationView conv={conv(turns)} turns={turns} onOpenDetailed={onOpenDetailed} />);
    expect(screen.queryByText("gpt-4o")).toBeNull();
    expect(screen.queryByText(/tokens/)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Show details" }));
    expect(screen.getByText("gpt-4o")).toBeInTheDocument();
    expect(screen.getAllByText(/tokens/).length).toBeGreaterThan(0);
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
