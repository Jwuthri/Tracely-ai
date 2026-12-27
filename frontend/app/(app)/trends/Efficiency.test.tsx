import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import type { CostReport } from "@/app/lib/costs";
import { Breakdown } from "./Breakdown";

const outcome = {
  conversations: 4, eligible: 2, successes: 1, eligible_usd: 8, per_success: 8,
  retry_calls: 1, retry_unpriced: 1, retry_usd: null,
};
const agent = { ...outcome, agent: "id", slug: "support", retry_trace: "test/trace" };
const costs: CostReport = {
  can_edit: false, project_id: "p", days: 7,
  agents: [], models: [], application: { reported_usd: 8, estimated_usd: 0, unpriced_calls: 1, calls: 4, tokens: 40 },
  evaluation: { estimated_usd: 0, unpriced_runs: 0 },
  month: { application_usd: 8, evaluation_usd: 0, unpriced: 1, forecast_usd: null, budget_cents: null },
  efficiency: { ...outcome, agents: [agent], retries: [agent] },
};

it("keeps outcome detail collapsed, then exposes coverage and real retry evidence", () => {
  render(<Breakdown costs={costs} ops={null} />);
  const summary = screen.getByText("Cost per successful conversation");
  expect(summary).toHaveTextContent("$8.00");
  expect(screen.getByText("Highest cost per success")).not.toBeVisible();
  fireEvent.click(summary);
  expect(screen.getByText(/2 of 4 conversations/)).toBeVisible();
  expect(screen.getByText("Unpriced")).toBeVisible();
  expect(screen.getByRole("link", { name: /possible retries for support/ })).toHaveAttribute(
    "href", "/traces/test%2Ftrace");
});

it("shows unavailable unit cost when nothing passed", () => {
  const efficiency = { ...outcome, successes: 0, per_success: null, agents: [], retries: [] };
  render(<Breakdown costs={{ ...costs, efficiency }} ops={null} />);
  expect(screen.getByText("Cost per successful conversation")).toHaveTextContent("—");
});
