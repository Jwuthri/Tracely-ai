import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MonthlyBudget } from "./MonthlyBudget";
import { Breakdown } from "./Breakdown";
import { EvalCostPanel } from "@/app/components/EvalCostPanel";
import { getEvaluatorCost } from "@/app/lib/api";
import type { CostReport } from "@/app/lib/costs";

const refresh = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));
vi.mock("@/app/lib/api", () => ({ getEvaluatorCost: vi.fn() }));

const month = { application_usd: 60, evaluation_usd: 10, budget_cents: 10000, forecast_usd: 84, unpriced: 1 };
const props = { project_id: "scope", can_edit: true, month };
const spend = { reported_usd: 7, estimated_usd: 1, calls: 4, tokens: 500, unpriced_calls: 1 };
const missing = { ...spend, reported_usd: 0, estimated_usd: 0, unpriced_calls: 4 };
const report: CostReport = {
  ...props, days: 7, application: spend, evaluation: { estimated_usd: .2, unpriced_runs: 1 },
  agents: [{ ...spend, slug: "concierge", agent_id: "one" }],
  models: [{ ...missing, model: "private" }, { ...spend, model: "known" }],
};

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

it("uses combined monthly spend for alerts, handling projections and missing data", () => {
  const view = render(<MonthlyBudget {...props} can_edit={false} />);
  expect(screen.queryByRole("button")).toBeNull();
  expect(screen.getByText("70%")).toBeVisible();
  expect(screen.getByRole("status")).toHaveTextContent("Within budget");
  expect(screen.getByText(/exclude 1 unpriced call/)).toBeVisible();
  const update = (change: Partial<CostReport["month"]>) =>
    view.rerender(<MonthlyBudget {...props} month={{ ...month, ...change }} />);
  update({ forecast_usd: 101 });
  expect(screen.getByRole("status")).toHaveTextContent("Projected over budget");
  update({ application_usd: 70, forecast_usd: null });
  expect(screen.getByRole("status")).toHaveTextContent("Approaching budget");
  expect(screen.getByText("—")).toBeVisible();
  update({ application_usd: 120, forecast_usd: 140 });
  expect(screen.getByRole("status")).toHaveTextContent("Budget reached · $30.00 over");
});

it("distinguishes the last whole cent from a sub-cent balance", () => {
  const display = (application_usd: number) => <MonthlyBudget {...props}
    month={{ ...month, budget_cents: 9, application_usd, evaluation_usd: 0, forecast_usd: .1 }} />;
  const view = render(display(.08));
  expect(screen.getByRole("status")).toHaveTextContent("Projected over budget · $0.01 remaining");
  view.rerender(display(.085));
  expect(screen.getByRole("status")).toHaveTextContent("Projected over budget · <$0.01 remaining");
});

it("saves decimal USD as integer cents with workspace guard and handles removal", async () => {
  const fetch = vi.fn().mockResolvedValue({ ok: true });
  vi.stubGlobal("fetch", fetch);
  render(<MonthlyBudget {...props} />);
  const click = (name: string) => fireEvent.click(screen.getByRole("button", { name }));
  click("Edit budget");
  const enter = (value: string) => fireEvent.change(screen.getByRole("textbox"), { target: { value } });
  for (const amount of ["", "1e2", "0", "-1", "1.234", "10000000.01"]) {
    enter(amount);
    click("Save");
    expect(screen.getByRole("alert")).toBeVisible();
  }
  expect(fetch).not.toHaveBeenCalled();
  enter("10.09");
  click("Save");
  await waitFor(() => expect(refresh).toHaveBeenCalledTimes(1));
  expect(fetch).toHaveBeenCalledWith("/api/trends/costs/budget", expect.objectContaining({
    body: '{"budget_cents":1009}', method: "PUT",
    headers: expect.objectContaining({ "X-Expected-Project": "scope" }),
  }));
  click("Edit budget");
  click("Remove budget");
  await waitFor(() => expect(refresh).toHaveBeenCalledTimes(2));
  expect(fetch.mock.calls[1][1].body).toBe('{"budget_cents":null}');
});

it("keeps the editor open if the active project changed", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: false, status: 409 }));
  render(<MonthlyBudget {...props} month={{ ...month, budget_cents: null }} />);
  fireEvent.click(screen.getByRole("button", { name: "Set budget" }));
  fireEvent.change(screen.getByRole("textbox"), { target: { value: "4" } });
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Workspace changed");
  expect(refresh).not.toHaveBeenCalled();
  expect(screen.getByRole("textbox")).toHaveValue("4");
});

it("counts application spend once and retains unpriced models without guessed costs", () => {
  render(<Breakdown ops={null} costs={report} />);
  expect(screen.getByRole("rowheader", { name: "concierge" })).toBeVisible();
  expect(screen.getByText("$8.00")).toBeVisible();
  expect(screen.getByText("$7.00")).toBeVisible();
  expect(screen.getByText("$1.00")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Model" }));
  const rows = screen.getAllByRole("row");
  expect(rows[1]).toHaveTextContent("known");
  expect(within(rows[2]).getAllByRole("cell")[0]).toHaveTextContent("—");
  fireEvent.click(screen.getByRole("button", { name: "Cost" }));
  expect(screen.getAllByRole("row")[2]).toHaveTextContent("private");
});

it("shows each judge model and flags unpriced grades", async () => {
  vi.mocked(getEvaluatorCost).mockResolvedValue({
    evaluators: {
      accuracy: { runs: 2, cost_usd_cents: 20, model: "big", models: ["small", "big"],
        input_tokens: 4, output_tokens: 4, total_tokens: 8 },
      custom: { runs: 1, unpriced_runs: 1, cost_usd_cents: 0, model: "custom-model",
        input_tokens: 4, output_tokens: 4, total_tokens: 8 },
    },
    summary: { days: 7, traces_in_window: 1, total_runs: 3, total_input_tokens: 8,
      total_output_tokens: 8, total_cost_usd_cents: 20 },
  });
  render(await EvalCostPanel({ days: 7, evaluation: report.evaluation }));
  expect(screen.getByText("small")).toBeVisible();
  expect(screen.getByText("big")).toBeVisible();
  expect(screen.getByText(/1 unpriced run excluded/)).toBeVisible();
  expect(within(screen.getAllByRole("row")[2]).queryByText("<¢")).toBeNull();
});

it("shows coverage and saves a workspace fallback for an unpriced model", async () => {
  const fetch = vi.fn().mockResolvedValue(Response.json({ model_rates: { private: { input: 1.5, output: 4 } } }));
  vi.stubGlobal("fetch", fetch);
  render(<Breakdown ops={null} costs={report} />);
  expect(screen.getByText(/75% priced/)).toBeVisible();
  fireEvent.click(screen.getByText(/Custom model prices/));
  fireEvent.change(screen.getByLabelText("Model ID"), { target: { value: "private" } });
  fireEvent.change(screen.getByLabelText(/Input USD/), { target: { value: "1.5" } });
  fireEvent.change(screen.getByLabelText(/Output USD/), { target: { value: "4" } });
  fireEvent.click(screen.getByRole("button", { name: "Add price" }));
  expect(await screen.findByRole("status")).toHaveTextContent("Price saved for future calls");
  expect(fetch).toHaveBeenCalledWith("/api/trends/costs/price", expect.objectContaining({
    headers: expect.objectContaining({ "X-Expected-Project": "scope" }),
    body: JSON.stringify({ model: "private", rates: {input: 1.5, output: 4} }),
  }));
});

it("links to a budget warning recipe only once a limit is set", () => {
  const { rerender } = render(<MonthlyBudget {...props} />);
  expect(screen.getByRole("link", { name: /Create budget alert/ })).toHaveAttribute(
    "href", expect.stringMatching(/\/settings\/alerts\/new\?recipe=\d+$/));
  rerender(<MonthlyBudget {...props} month={{ ...month, budget_cents: null }} />);
  expect(screen.queryByRole("link")).toBeNull();
});
