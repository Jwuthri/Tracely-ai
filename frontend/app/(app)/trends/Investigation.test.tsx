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

it("restores a fixed investigation and keeps comparison and grouping in the copied link", async () => {
  const fetch = vi.fn().mockImplementation(async () => Response.json(sample));
  const writeText = vi.fn();
  vi.stubGlobal("fetch", fetch);
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
  render(<Explorer {...props} query={{ metric: "failures", day: dates[14], group: "model", offset: "7", asof: now }} />);
  expect(await screen.findByRole("link", { name: /Failure trace for m1/ })).toBeVisible();
  expect(new URL(fetch.mock.calls[0][0], location.origin).searchParams.get("offset")).toBe("7");
  const date = screen.getByLabelText("Comparison date (UTC)");
  expect(date).toHaveValue("2025-12-31");
  fireEvent.change(date, { target: { value: "2025-12-24" } });
  expect(screen.queryByRole("link", { name: /Failure trace for m1/ })).toBeNull();
  expect(await screen.findByRole("link", { name: /Failure trace for m1/ })).toBeVisible();
  expect(new URL(fetch.mock.calls[1][0], location.origin).searchParams.get("offset")).toBe("14");
  fireEvent.click(screen.getByRole("button", { name: /^version$/i }));
  fireEvent.click(screen.getByRole("button", { name: "Copy link" }));
  const url = new URL(writeText.mock.calls[0][0]);
  expect(url.pathname).toBe("/trends");
  expect(Object.fromEntries(url.searchParams)).toEqual({
    project: "proj", view: "overview", metric: "failures", group: "version", offset: "14", days: "14",
    day: dates[14], asof: now,
  });
  expect(await screen.findByText("Copied")).toBeVisible();
  Reflect.deleteProperty(navigator, "clipboard");
});

it("plots one complete UTC date and uses the same bounds for traces, CSV and the investigation", async () => {
  const fetch = vi.fn().mockResolvedValue(Response.json(sample));
  vi.stubGlobal("fetch", fetch);
  const date = dates[12];
  const end = dates[13] + "T00:00:00.000Z";
  const { container } = render(<Explorer {...props} dates={[date]} days={1} now={end}
    query={{ day: date, start: date, end: date, metric: "failures" }} />);
  expect(container.innerHTML).not.toMatch(/NaN|Infinity|Partial<|days are partial/);
  expect(screen.getByRole("slider")).toHaveAttribute("aria-valuenow", "1");
  expect(container.querySelector("path[d^='M500,']")).not.toBeNull();
  const csv = decodeURIComponent(screen.getByRole("link", { name: "CSV" }).getAttribute("href")!);
  expect(csv).toContain(date + ",false,100,40,40");
  const link = screen.getByRole("link", { name: /Failing traces/ }).getAttribute("href")!;
  expect(Object.fromEntries(new URL(link, location.origin).searchParams)).toEqual({
    from: date + "T00:00:00.000Z", to: end, filter: "failing",
  });
  expect(await screen.findByText(/accounts for 100%/)).toBeVisible();
  expect(Object.fromEntries(new URL(fetch.mock.calls[0][0], location.origin).searchParams)).toEqual({
    metric: "failures", start: date + "T00:00:00.000Z", end,
  });
});

const empty = { notes: [], views: [] };
const history = { ...props.history, library: empty };

it("saves rolling views without freezing time, then saves a selected day with its exact cut-off", async () => {
  const fetch = vi.fn().mockImplementation(async (_url, options) =>
    Response.json({ ...empty, views: [{ ...JSON.parse(options.body), can_delete: true, id: "saved" }] }));
  vi.stubGlobal("fetch", fetch);
  render(<Explorer {...props} history={history} />);
  fireEvent.click(screen.getByRole("button", { name: "Saved views" }));
  async function save(label: string) {
    fireEvent.change(screen.getByLabelText("View name"), { target: { value: label } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    const link = await screen.findByRole("link", { name: label });
    return Object.fromEntries(new URL(link.getAttribute("href")!, location.origin).searchParams);
  }
  const rolling = { view: "overview", days: "14", project: "proj", metric: "traces" };
  expect(await save("Weekly volumes")).toEqual(rolling);
  expect(fetch.mock.calls[0][1].headers["X-Expected-Project"]).toBe("proj");
  fireEvent.keyDown(screen.getByRole("slider"), { key: "End" });
  expect(await save("Spike")).toEqual({ ...rolling, day: dates[14], offset: "1", group: "agent", asof: now });
});

it("shows shared notes alongside private legacy notes, with author-scoped removal", async () => {
  const note = { label: "Teammate", id: "1", date: dates[12], can_delete: false };
  const library = { ...empty, notes: [note] };
  const added = { ...note, date: dates[14], label: "Published", id: "2", can_delete: true };
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({ ...empty, notes: [added, note] }))
    .mockResolvedValueOnce(Response.json(library));
  vi.stubGlobal("fetch", fetch);
  const key = "tracely:deployments:proj";
  localStorage.setItem(key, JSON.stringify([{ label: "Private", date: dates[14] }]));
  render(<Explorer {...props} history={{ ...history, library }} />);
  fireEvent.click(screen.getByRole("button", { name: /Deployments/ }));
  expect(screen.getByText("This browser")).toBeVisible();
  expect(screen.getByText("Teammate")).toBeVisible();
  expect(screen.queryByRole("button", { name: "Remove Teammate" })).toBeNull();
  fireEvent.change(screen.getByLabelText("Deployment label"), { target: { value: added.label } });
  fireEvent.click(screen.getByRole("button", { name: "Add note" }));
  const remove = await screen.findByRole("button", { name: "Remove Published" });
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ date: dates[14], label: "Published" });
  expect(localStorage.getItem(key)).not.toContain("Published");
  fireEvent.click(remove);
  expect(await screen.findByText("Workspace")).toBeVisible();
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ remove: "2" });
  localStorage.removeItem(key);
});

it("keeps unsaved workspace notes editable on conflict without storing them locally", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 409 })));
  render(<Explorer {...props} history={history} />);
  fireEvent.click(screen.getByRole("button", { name: /Deployments/ }));
  fireEvent.change(screen.getByLabelText("Deployment label"), { target: { value: "Draft" } });
  fireEvent.click(screen.getByRole("button", { name: "Add note" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Workspace or library changed");
  expect(screen.getByLabelText("Deployment label")).toHaveValue("Draft");
  expect(localStorage.getItem("tracely:deployments:proj")).toBeNull();
});

it("keeps ordinary dashboards switchable while pinning selected investigations", () => {
  const original = location.href;
  try {
    window.history.replaceState(null, "", "/trends");
    render(<Explorer {...props} history={history} />);
    const params = () => new URLSearchParams(location.search);
    expect(params().has("project")).toBe(false);
    fireEvent.keyDown(screen.getByRole("slider"), { key: "End" });
    expect(params().get("project")).toBe("proj");
    expect(params().get("day")).toBe(dates[14]);
    fireEvent.click(screen.getByRole("button", { name: "Close investigation" }));
    expect(params().has("project")).toBe(false);
  } finally {
    window.history.replaceState(null, "", original);
  }
});
