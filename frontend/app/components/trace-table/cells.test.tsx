import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { ConvNode } from "../../lib/api";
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
