import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it } from "vitest";
import type { CostReport } from "@/app/lib/costs";
import { CostAdvice } from "./CostAdvice";

const comparable = { input: 1_000_000, output: 500_000, calls: 5, usd: 10 };
const spend = {
  reported_usd: 8, estimated_usd: 4, unpriced_calls: 6, calls: 13, tokens: 2_000_000,
};
const base = {
  conversations: 4, eligible: 1, successes: 1, eligible_usd: 1, per_success: 1,
  retry_calls: 4, retry_unpriced: 1, retry_usd: 6,
};
const report: CostReport = {
  project_id: "p", can_edit: false, days: 8, elapsed_days: 7.5,
  application: spend,
  models: [{ ...spend, comparable, model: "omni" }, { ...spend, model: "total-only" }],
  agents: [{ ...spend, comparable, agent_id: "a", slug: "agent-a" }],
  gaps: { missing_model: 1, missing_tokens: 2, missing_price: 3 },
  evaluation: { estimated_usd: 0, unpriced_runs: 0 },
  month: { application_usd: 10, evaluation_usd: 0, unpriced: 0, forecast_usd: 20, budget_cents: 100 },
  efficiency: { ...base, agents: [], retries: [{ ...base, agent: "b", slug: "agent-b", retry_trace: "a/b" }] },
};

function open(costs = report) {
  render(<CostAdvice costs={costs} />);
  fireEvent.click(screen.getByText("Cost opportunities"));
}

function enter(input: string, output: string) {
  fireEvent.change(screen.getByLabelText("Input USD / 1M"), { target: { value: input } });
  fireEvent.change(screen.getByLabelText("Output USD / 1M"), { target: { value: output } });
}

it("ranks opportunities, links evidence and explains missing costs", () => {
  open();
  expect(screen.getByText(/1 missing model ID/)).toBeVisible();
  expect(screen.getByText(/2 missing token usage/)).toBeVisible();
  expect(screen.getByText(/3 with a model and usage/)).toBeVisible();
  expect(screen.getByText(/Ask an admin/)).toBeVisible();
  const rows = screen.getAllByRole("listitem");
  expect(rows).toHaveLength(2);
  expect(within(rows[0]).getByRole("link")).toHaveAttribute("href", "/traces/a%2Fb");
  expect(rows[0]).toHaveTextContent("$12.00");
  expect(rows[1]).toHaveTextContent("$8.00");
  expect(rows[1]).toHaveTextContent("300,000 per call");
});

it("compares only matching priced tokens, including increased and zero rates", () => {
  open();
  expect(screen.getAllByRole("option")).toHaveLength(1);
  enter("1", "4");
  expect(screen.getByRole("status")).toHaveTextContent("$10.00 → $3.00 across 5 priced calls. $28.00 less");
  expect(screen.getAllByRole("listitem")[0]).toHaveTextContent("omni");
  enter("12", "2");
  expect(screen.getByRole("status")).toHaveTextContent("$12.00 more");
  expect(screen.getAllByRole("listitem")).toHaveLength(2);
  enter("0", "0");
  expect(screen.getByRole("status")).toHaveTextContent("$40.00 less");
  for (const invalid of ["-1", "0x01", "1e5", "Infinity", "100001"]) {
    enter(invalid, "0");
    expect(screen.getByRole("status")).toHaveTextContent("Use rates between");
  }
});

it("does not extrapolate brief windows or offer simulation without a price basis", () => {
  open({ ...report, elapsed_days: .25, models: [] });
  expect(screen.queryByRole("combobox")).toBeNull();
  expect(screen.getByText(/Select at least 24 hours/)).toBeVisible();
  expect(screen.getAllByRole("listitem")[0]).toHaveTextContent("$3.00");
});
