import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it } from "vitest";
import type { ReleaseReport, ReleaseSample } from "@/app/lib/releases";
import { ReleaseHealth } from "./ReleaseHealth";

const before: ReleaseSample = {
  version: "shipping-1", label: "v1", traces: 50, evaluated: 50, failures: 0, errors: 0,
  p95: 400, priced_count: 49, mean_cost: .02, example: "first:id",
};
const after = { ...before, version: "shipping-2", label: "v2", example: "second:id",
  failures: 10, errors: 10, p95: 800, mean_cost: .04 };
const rollout = {
  agent_id: "shipping", agent: "Shipping", start: "2026-05-01T06:00:00Z",
  cut: "2026-05-02T06:00:00Z", end: "2026-05-03T06:00:00Z", before, after,
};
const report = (...items: ReleaseReport["items"]) => ({ project_id: "one", items });

function openShipping() {
  fireEvent.click(screen.getByText("Shipping"));
}

it("surfaces review first, with the release, coverage, deltas and scoped evidence", () => {
  const other = { ...rollout, agent_id: "two", agent: "Refunds", before: null };
  render(<ReleaseHealth report={report(other, rollout)} />);
  expect(screen.getByText("1 to review")).toBeVisible();
  expect(document.querySelector("summary")).toHaveTextContent("Shipping");
  openShipping();
  expect(screen.getByText("High confidence")).toBeVisible();
  const panel = within(screen.getByText("Shipping").closest("details")!);
  expect(panel.getAllByText("50 traces · 100% graded · 98% priced")).toHaveLength(2);
  expect(panel.getByText("May 2 06:00")).toBeVisible();
  const table = within(panel.getByRole("table"));
  expect(table.getAllByText("Regression")).toHaveLength(4);
  expect(table.getAllByText("+20 pp")).toHaveLength(2);
  expect(table.getAllByText("+100%")).toHaveLength(2);
  expect(panel.getByRole("link", { name: /Compare example/ })).toHaveAttribute("href", "/traces/first%3Aid?compare=second%3Aid");
  expect(panel.getByRole("link", { name: /After trace/ })).toHaveAttribute("href", "/traces/second%3Aid");
});

it("keeps runtime regressions visible when grade and price coverage are low", () => {
  render(<ReleaseHealth report={report({ ...rollout, after: {
    ...after, evaluated: 25, priced_count: 0, mean_cost: null,
  } })} />);
  openShipping();
  expect(screen.getByText("Limited confidence")).toBeVisible();
  expect(screen.getByRole("row", { name: /Failure rate/ })).toHaveTextContent("40%Limited data");
  expect(screen.getByRole("row", { name: /Cost/ })).toHaveTextContent("—Limited data");
  expect(screen.getAllByText("Regression")).toHaveLength(2);
  expect(screen.getByText("Review")).toBeVisible();
});

it("withholds judgments for tiny samples, absent baselines and missing reports", () => {
  const { rerender } = render(<ReleaseHealth report={report({ ...rollout, after: {
    ...after, traces: 19, evaluated: 19, priced_count: 19,
  } })} />);
  openShipping();
  expect(screen.getAllByText("Limited data")).toHaveLength(4);
  expect(screen.getByText("Partial data")).toBeVisible();
  rerender(<ReleaseHealth report={report({ ...rollout, before: null })} />);
  expect(screen.getByText("No baseline")).toBeVisible();
  expect(screen.queryByText(/Compare example/)).toBeNull();
  rerender(<ReleaseHealth report={report()} />);
  expect(screen.getByText(/No new versions detected/)).toBeVisible();
  rerender(<ReleaseHealth report={null} />);
  expect(screen.getByText(/couldn’t load/)).toBeVisible();
});

it("detects improvements and ignores fluctuations below either threshold", () => {
  render(<ReleaseHealth report={report({ ...rollout, before: {
    ...after, p95: 190, mean_cost: .0001, errors: 2,
  }, after: { ...before, p95: 95, mean_cost: .00005 } })} />);
  openShipping();
  expect(screen.getByText("Improved")).toBeVisible();
  expect(screen.getAllByText("Improvement")).toHaveLength(1);
  expect(screen.getByRole("row", { name: /Failure rate/ })).toHaveTextContent("−20 pp");
});

it("limits the initial list without dropping other agents", () => {
  const items = Array.from({ length: 4 }, (_, i) => ({ ...rollout, agent_id: String(i), agent: "Agent " + i }));
  render(<ReleaseHealth report={report(...items)} />);
  expect(screen.queryByText("Agent 3")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: /Show more agents/ }));
  expect(screen.getByText("Agent 3")).toBeVisible();
});
