import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Trends } from "@/app/lib/api";
import { Explorer } from "./Explorer";
import { calendar } from "./series";

const now = "2026-01-07T12:30:00.000Z";
const dates = calendar(now, 14);
const trends: Trends = {
  days: 14, gates_daily: [],
  daily: dates.map((date, i) => ({ date, traces: 100, failures: i === 12 ? 40 : 2 })),
  summary: { total_traces: 1500, total_failures: 68, failure_rate: .045, gate_runs: 0, gate_pass_rate: 0,
    cases: 2, open_clusters: 0, resolved_clusters: 0, mttr_hours: null },
};
const props = { now, dates, days: 14, trends, ops: null, costs: false, history: {
  project_id: "proj",
  versions: [{ agent: "planner", version: "v3", registered_at: dates[12] + "T05:00:00Z" }],
} };
const pair = { before: { n: 100, value: 2 }, after: { n: 100, value: 40 } };
const row = { ...pair, effect: 38, example: "failed/1", prior_example: null };
const sample = { ...pair, delta: 38, project_id: "proj",
  groups: { agent: [{ ...row, name: "planner" }], model: [{ ...row, name: "m1" }], version: [] },
};
afterEach(() => vi.unstubAllGlobals());

it("explains a selected anomaly and reuses the comparison when switching dimensions", async () => {
  const fetch = vi.fn().mockResolvedValue(Response.json(sample));
  vi.stubGlobal("fetch", fetch);
  render(<Explorer {...props} />);
  fireEvent.click(screen.getByRole("button", { name: /Anomalies/ }));
  fireEvent.click(screen.getByRole("button", { name: /Median 2% over/ }));
  const panel = within(screen.getByRole("region", { name: "Investigate day" }));
  expect(await panel.findByText(/accounts for 100%/)).toBeVisible();
  expect(panel.getByRole("link", { name: /Failure trace for planner/ })).toHaveAttribute("href", "/traces/failed%2F1");
  expect(panel.getByText(/Nearby deployments/)).toHaveTextContent("planner · v3");
  fireEvent.click(panel.getByRole("button", { name: /^model$/i }));
  expect(panel.getByRole("link", { name: /Failure trace for m1/ })).toBeVisible();
  expect(fetch).toHaveBeenCalledTimes(1);
  const url = new URL(fetch.mock.calls[0][0], "https://example.org");
  expect(Object.fromEntries(url.searchParams)).toEqual({
    metric: "failures", start: "2026-01-05T00:00:00.000Z", end: "2026-01-06T00:00:00.000Z",
  });
  expect(fetch.mock.calls[0][1].headers["X-Expected-Project"]).toBe("proj");
  fireEvent.click(panel.getByRole("button", { name: "Close investigation" }));
  expect(screen.queryByRole("region", { name: "Investigate day" })).toBeNull();
});

it("preserves partial day bounds, cancels stale selections and rejects a changed workspace", async () => {
  const fetch = vi.fn().mockResolvedValue(Response.json({ ...sample, project_id: "other" }));
  vi.stubGlobal("fetch", fetch);
  render(<Explorer {...props} />);
  fireEvent.keyDown(screen.getByRole("slider"), { key: "Home" });
  fireEvent.keyDown(screen.getByRole("slider"), { key: "End" });
  expect(await screen.findByText(/Workspace changed/)).toBeVisible();
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(new URL(fetch.mock.calls[0][0], "https://example.org").searchParams.get("end")).toBe(now);
  expect(screen.queryByText(/accounts for/)).toBeNull();
});
