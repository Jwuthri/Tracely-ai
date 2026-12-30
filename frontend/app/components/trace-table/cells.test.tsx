import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { ConvNode, FullTurn, SpanOut } from "../../lib/api";
import { renderCell } from "./cells";
import { COLUMNS } from "./columns";

const col = COLUMNS.find((c) => c.key === "conversation")!;
const cell = (first_input: string) =>
  render(<>{renderCell(col, { level: "C", conv: { thread: "t1", first_input } as ConvNode, agentCount: 1 })}</>);

describe("conversation title cell", () => {
  it("shows a short title as the opening message's pill too", () => {
    cell("Where is my order ORD-4471?");
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getByRole("button")).toHaveTextContent(/user\s*where is my order/i);
  });

  it("shows a long title as the opening message's pill", () => {
    cell("create a sales agent for puravida https://www.puravida.com.br/whey?utm_source=google&utm_medium=cpc");
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getByRole("button")).toHaveTextContent(/user\s*create a sales agent/i);
  });
});

it("shows the version that graded a score separately from the current evaluator", async () => {
  const evaluator = {
    id: "check", name: "Helpful", revision: 4, score_name: "helpful", kind: "llm_judge" as const,
    level: "CONVERSATION" as const, enabled: true, description: "Newest description", config: {},
  };
  const conv = { thread: "thread", scores: [{
    name: "helpful", evaluation_level: "CONVERSATION", evaluator_id: "check", evaluator_revision: "2",
    observation_id: null, value: null, verdict: "PASS", comment: "Relevant", data_type: "BOOLEAN",
  }] } as ConvNode;
  render(<>{renderCell({ ...col, evaluator }, { level: "C", conv, agentCount: 1 })}</>);
  fireEvent.click(screen.getByText("Relevant"));
  expect(await screen.findByText("v2 · current v4")).toBeVisible();
  expect(screen.queryByText("Newest description")).toBeNull();
});

describe("Detailed model inputs", () => {
  function step(input: unknown, type = "GENERATION", field = "input") {
    const span = { type, input: JSON.stringify(input), output: JSON.stringify(input) } as SpanOut;
    const column = COLUMNS.find(c => c.key === field)!;
    return render(<>{renderCell(column, { level: "S", span, turn: {} as FullTurn, index: 9 })}</>);
  }

  it("shows the captured history before opening the full prompt", () => {
    step([
      { role: "system", content: "Use weather reports" },
      { role: "user", content: "Weather in SF?" },
      { role: "assistant", content: "Sunny" },
      { role: "user", content: "And New York?" },
      { role: "assistant", content: "Cloudy" },
      { role: "user", content: "Where for a picnic?" },
    ]);
    const button = screen.getByRole("button");
    expect(button).toHaveTextContent("System");
    expect(button).toHaveTextContent("2 prior turns");
    expect(button).toHaveTextContent("Where for a picnic?");
    expect(screen.queryByText("Use weather reports")).toBeNull();
    fireEvent.click(button);
    expect(screen.getByText("Use weather reports")).toBeVisible();
    expect(screen.getByText("Weather in SF?")).toBeVisible();
  });

  it("reports a single request even on a later step, ignoring empty instructions", () => {
    step([{ role: "system", content: " " }, { role: "user", content: "Hello" }]);
    expect(screen.getByRole("button")).toHaveTextContent("No system");
    expect(screen.getByRole("button")).toHaveTextContent("0 prior turns");
  });

  it("counts human requests, excluding tool results and extra instructions", () => {
    step({ messages: [
      { role: "developer", content: [{ type: "text", text: "Use tools" }] },
      { role: "human", content: "First" },
      { role: "ai", content: "Answer" },
      { role: "user", content: "Follow-up" },
      { role: "assistant", tool_calls: [{ function: { name: "lookup" } }] },
      { role: "tool", content: "Result" },
      { role: "user", content: [{ type: "tool_result", content: "Another result" }] },
    ] });
    expect(screen.getByText("System")).toBeVisible();
    expect(screen.getByText("1 prior turn")).toBeVisible();
  });

  it("includes separately captured instructions in the preview and popover", () => {
    step({ system: "Answer briefly", messages: [{ role: "user", content: "Hello" }] });
    expect(screen.getByText("System")).toBeVisible();
    fireEvent.click(screen.getByRole("button"));
    expect(screen.getByText("Answer briefly")).toBeVisible();
  });

  it("leaves agent inputs, outputs and unstructured text alone", () => {
    const message = { role: "user", content: "Hello" };
    step(message, "AGENT");
    step(message, "GENERATION", "output");
    step("plain text");
    expect(screen.queryByText(/prior turns?/)).toBeNull();
  });
});
