import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { Ops, Trends } from "@/app/lib/api";
import { getOps, getTrends } from "@/app/lib/api";
import { Compare } from "./Compare";
import { detectAnomalies } from "./anomalies";
import { Explorer } from "./Explorer";
import { Breakdown } from "./Breakdown";
import { GateSummary } from "./Overview";
import { calendar, metrics, tracesLink, weeklyChange } from "./series";

vi.mock("@/app/lib/trends", () => ({ getVersionHistory: vi.fn().mockResolvedValue(null) }));
vi.mock("@/app/lib/api", () => ({ getOps: vi.fn(), getTrends: vi.fn() }));

const now = "2026-01-07T12:30:00.000Z";
const dates = calendar(now, 14);
const trends: Trends = {
  days: 14, gates_daily: [],
  daily: [
    { date: dates[6], traces: 100, failures: 5 },
    { date: dates[13], traces: 50, failures: 4 },
    { date: dates[14], traces: 1, failures: 0 },
  ],
  summary: { total_traces: 151, total_failures: 9, failure_rate: .06, gate_runs: 0, gate_pass_rate: 0,
    cases: 2, open_clusters: 0, resolved_clusters: 0, mttr_hours: null },
};
const ops: Ops = {
  days: 14, models: [], slowest: [],
  daily: [{ date: dates[14], traces: 1, errors: 0, p50: 0, p95: 0, p99: 0, tokens: 50, cost: 0 }],
  summary: { traces: 1, errors: 0, p50: 0, p95: 0, p99: 0, tokens: 50, cost: 0, error_rate: 0,
    traces_per_day: .1, ttft_p50: 0, cost_per_1k_traces: 0, llm_calls: 1 },
};

describe("Trends", () => {
  it("keeps partial dates and clips drilldowns at both edges of the rolling window", () => {
    expect(dates).toHaveLength(15);
    expect(dates[0]).toBe("2025-12-24");
    const query = (day: string) => new URL(tracesLink(now, 14, day), "http://test").searchParams;
    expect(query(dates[0]).get("from")).toBe("2025-12-24T12:30:00.000Z");
    expect(query(dates[0]).get("to")).toBe("2025-12-25T00:00:00.000Z");
    expect(query(dates[14]).get("to")).toBe(now);
  });

  it("keeps missing percentiles and rates distinct from measured zeroes", () => {
    const [volume, failure, latency] = metrics(dates, trends, ops, false);
    expect(volume.values[0]).toBe(0);
    expect(failure.values[0]).toBeNull();
    expect(failure.values[14]).toBe(0);
    expect(latency.values[0]).toBeNull();
    expect(latency.values[14]).toBe(0);
    expect(metrics(dates, null, ops, true).map(m => m.label)).toEqual(["Tokens"]);
  });

  it("compares complete weekdays only and distinguishes rates from relative changes", () => {
    const [volume, failure] = metrics(dates, trends, null, false);
    expect(weeklyChange(volume, 13)).toBe("↓ 50%");
    expect(weeklyChange(failure, 13)).toBe("↑ 3 pp");
    expect(weeklyChange(volume, 14)).toBeNull();
    expect(weeklyChange(volume, 7)).toBeNull();
    expect(weeklyChange(volume, 10)).toBeNull();
  });

  it("drills into a selected day from the keyboard and exports unrounded counts", () => {
    render(<Explorer dates={dates} now={now} days={14} trends={trends} ops={null} costs={false} />);
    fireEvent.click(screen.getByRole("button", { name: /Failure rate/ }));
    const slider = screen.getByRole("slider");
    fireEvent.keyDown(slider, { key: "ArrowLeft" });
    expect(slider).toHaveAttribute("aria-valuetext", "2026-01-06, 8%, ↑ 3 pp vs last week");
    expect(screen.getByRole("link", { name: /Failing traces/ })).toHaveAttribute("href", tracesLink(now, 14, dates[13], true));
    fireEvent.keyDown(slider, { key: "Escape" });
    expect(screen.getByRole("link", { name: /Failing traces/ })).toHaveAttribute("href", tracesLink(now, 14, undefined, true));
    fireEvent.click(screen.getByRole("button", { name: "Show table" }));
    expect(screen.getByRole("columnheader", { name: "Failures" })).toBeVisible();
    const csv = decodeURIComponent(screen.getByRole("link", { name: "CSV" }).getAttribute("href")!);
    expect(csv).toContain("2026-01-06,false,50,8,4");
    expect(csv).toContain("2025-12-24,true,0,,0");
  });

  it("does not invent a pass rate for a project with no runs", () => {
    render(<GateSummary trends={trends} dates={dates} />);
    expect(screen.getByText(/No runs/)).toBeVisible();
    expect(screen.queryByText(/0%/)).toBeNull();
  });

  it("distinguishes other gate outcomes from failures", () => {
    render(<GateSummary trends={{ ...trends, summary: { ...trends.summary, gate_runs: 4 },
      gates_daily: [{ date: dates[6], passed: 2, failed: 1 }] }} dates={dates} />);
    expect(screen.getByText("50%")).toBeVisible();
    expect(screen.getByText("1 other")).toBeVisible();
  });

  it("sorts operations numerically in both directions", () => {
    const rows = [30, 120].map(p95 => ({ name: "op" + p95, type: "TOOL", p95, p50: 10, max: 150, errors: 0, calls: 5 }));
    render(<Breakdown costs={false} ops={{ ...ops, slowest: rows }} />);
    const first = () => within(screen.getAllByRole("row")[1]).getByRole("rowheader");
    expect(first()).toHaveTextContent("op120");
    fireEvent.click(screen.getByRole("button", { name: "p95" }));
    expect(first()).toHaveTextContent("op30");
  });

  it("loads only the selected date range and replaces empty charts with onboarding", async () => {
    vi.mocked(getOps).mockResolvedValue({ ...ops, summary: { ...ops.summary, traces: 0 }, daily: [] });
    vi.mocked(getTrends).mockResolvedValue({ ...trends, summary: { ...trends.summary, total_traces: 0 }, daily: [] });
    const Page = (await import("./page")).default;
    const page = await Page({ searchParams: Promise.resolve({ days: "7" }) });
    const dashboard = page.props.children[2];
    render(await dashboard.type(dashboard.props));
    expect(getOps).toHaveBeenCalledWith(7, expect.stringMatching(/^start=.*&end=/));
    expect(getTrends).toHaveBeenCalledWith(7, expect.stringMatching(/^start=.*&end=/));
    expect(screen.getByText("No traces in the last 7 days")).toBeVisible();
    expect(screen.queryByRole("slider")).toBeNull();
    expect(screen.getByText("Regression tests")).toBeVisible();
  });
});

const steady: Trends = {
  ...trends,
  daily: dates.map((date, i) => ({ date, traces: 100, failures: i === 12 ? 40 : 2 })),
  summary: { ...trends.summary, total_traces: 1500, total_failures: 68 },
};
const history = {
  project_id: "project-a",
  versions: [{ agent: "writer", version: "v3", registered_at: dates[12] + "T05:00:00Z" }],
};
const props = { dates, now, days: 14, trends: steady, ops: null, costs: false, history };

describe("automatic anomalies", () => {
  const [volume, rate] = metrics(dates, steady, null, false);
  const samples = volume.values as number[];

  it("compares only complete days to earlier data and suppresses repeated weekly peaks", () => {
    const values = samples.map((v, i) => [0, 2, 6, 13, 14].includes(i) ? 500 : v);
    expect(detectAnomalies({ ...volume, values }, values).anomalies).toEqual([
      { day: 6, observed: 500, baseline: 100, history: 5, samples: 500 },
    ]);
  });

  it("rejects gaps, tiny samples, noisy histories and small changes on flat series", () => {
    expect(detectAnomalies(rate, samples.map(() => 10)).checked).toBe(0);
    expect(detectAnomalies(rate, samples.map((v, i) => i === 12 ? 20 : v)).anomalies).toEqual([]);
    expect(detectAnomalies({ ...rate, values: rate.values.map((v, i) => i < 10 ? null : v) }, samples).checked).toBe(0);
    const noisy = [0, 100, 200, 300, 400, 500, 600, 0];
    expect(detectAnomalies({ ...volume, values: noisy }, noisy).anomalies).toEqual([]);
    const flat = [0, 100, 100, 100, 100, 100, 115, 0];
    expect(detectAnomalies({ ...volume, values: flat }, flat).anomalies).toEqual([]);
  });

  it("handles p99 sample sizes and avoids treating unreported costs as a drop", () => {
    const daily = dates.map((date, i) => ({
      ...ops.daily[0], date, traces: i === 12 ? 99 : 100, p99: i === 12 ? 4000 : 200, cost: i === 11 ? 0 : 5,
    }));
    const data = { ...ops, daily, summary: { ...ops.summary, cost: 70 } };
    const latency = metrics(dates, null, data, false)[2];
    const cost = metrics(dates, null, data, true)[0];
    expect(detectAnomalies(latency, daily.map(d => d.traces)).anomalies).toEqual([]);
    expect(detectAnomalies(latency, samples).anomalies[0].observed).toBe(4000);
    expect(detectAnomalies(cost, samples).anomalies).toEqual([]);
  });

  it("opens the flagged metric and day, exposing the baseline and filtered trace link", () => {
    render(<Explorer {...props} />);
    fireEvent.click(screen.getByRole("button", { name: /Anomalies/ }));
    fireEvent.click(screen.getByRole("button", { name: /Median 2% over 11 days/ }));
    expect(screen.getByRole("slider")).toHaveAttribute("aria-valuetext", expect.stringContaining("40%, ↑ 38 pp vs last week, Anomaly · median 2%, Registered · writer · v3"));
    expect(screen.getByRole("link", { name: /Failing traces/ })).toHaveAttribute("href", tracesLink(now, 14, dates[12], true));
  });
});

describe("deployment markers", () => {
  it("keeps registration and manual notes distinct and stores notes only for the active project", async () => {
    const view = render(<Explorer key="a" {...props} />);
    const open = () => fireEvent.click(screen.getByRole("button", { name: /Deployments/ }));
    open();
    expect(screen.getByText("First registered")).toBeVisible();
    fireEvent.change(screen.getByLabelText("Deployment label"), { target: { value: "Canary" } });
    fireEvent.click(screen.getByRole("button", { name: "Add note" }));
    await waitFor(() => expect(screen.getByRole("slider")).toHaveAttribute("aria-valuetext", expect.stringContaining("Manual · Canary")));
    view.rerender(<Explorer key="b" {...props} history={{ project_id: "project-b", versions: [] }} />);
    open();
    expect(screen.queryByText("Canary")).toBeNull();
    view.rerender(<Explorer key="a" {...props} />);
    open();
    fireEvent.click(screen.getByRole("button", { name: "Remove Canary" }));
    expect(screen.queryByText("Canary")).toBeNull();
    expect(screen.getByText("First registered")).toBeVisible();
  });

  it("explains temporary storage if version history fails", () => {
    render(<Explorer {...props} history={null} />);
    fireEvent.click(screen.getByRole("button", { name: /Deployments/ }));
    expect(screen.getByText(/Manual notes last until/)).toBeVisible();
  });
});

describe("agent comparisons", () => {
  const agents = ["one", "two", "three"].map((slug, i) => ({
    agent_id: "id-" + i, slug, traces: 100 * (i + 1), failures: 12, errors: i, p50: 50, p95: 300, tokens: 600,
  }));

  it("changes agents, keeps them distinct and uses each agent’s own denominator", () => {
    render(<Compare agents={agents} now={now} days={14} />);
    const [a, b] = screen.getAllByRole("combobox");
    expect(within(a).getByRole("option", { name: "two" })).toBeDisabled();
    expect(screen.getByText("−6 pp")).toBeVisible();
    fireEvent.change(b, { target: { value: "id-2" } });
    expect(screen.getByText("−8 pp")).toBeVisible();
    expect(screen.getByRole("link", { name: /View 300 traces/ })).toHaveAttribute("href", tracesLink(now, 14) + "&agent=id-2");
    expect(screen.getByRole("row", { name: /Tokens \/ trace/ })).toHaveTextContent("62−4");
    fireEvent.click(screen.getByRole("button", { name: "Swap" }));
    expect(screen.getByText("+8 pp")).toBeVisible();
  });

  it("explains the minimum without inventing a second agent", () => {
    render(<Compare agents={agents.slice(0, 1)} now={now} days={7} />);
    expect(screen.getByText(/Comparison needs two agents/)).toBeVisible();
    expect(screen.queryByRole("table")).toBeNull();
  });
});
