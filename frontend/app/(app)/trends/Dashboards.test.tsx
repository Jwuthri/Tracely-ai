import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { addFilter, fit, filterLabel, problem, type Answer, type Chart, type Library } from "@/app/lib/metrics";
import { Dashboards } from "./Dashboards";
import { paint } from "./MetricChart";

const router = vi.hoisted(() => ({ push: vi.fn(), refresh: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));

const range = { start: "2026-01-01T12:00:00.000Z", end: "2026-01-03T12:00:00.000Z" };
const buckets = ["01", "02", "03"].map((d, i) => ({ at: `2026-01-${d}T00:00:00Z`, partial: i !== 1 }));
const answer = (over: Partial<Answer> = {}): Answer => ({
  project_id: "p1", measure: "traces", aggregation: "count", unit: "count", bucket: "none", buckets: [],
  total: { value: 12, samples: 12 }, groups: { total: 0, shown: 0, in_other: 0 }, overlapping: false, series: [], ...over,
});
const by = (label: string, value: number | null, points: (number | null)[] = []) => ({
  other: false, group: [{ dimension: "agent", value: label, label }], value, samples: 5,
  points: points.map((v, i) => ({ at: buckets[i].at, value: v, samples: v === null ? 0 : 1 })),
});
const chart = (over: Partial<Chart> = {}): Chart => ({ id: "c1", title: "Volume", type: "number", query: { measure: "traces" }, ...over });
const library = (charts: Chart[], can_edit = true): Library => ({ project_id: "p1", can_edit, dashboards: [
  { id: "starter", name: "Starter", revision: 0, can_delete: false, config: { days: 14, filters: [], charts } },
  { id: "d1", name: "Ours", revision: 3, can_delete: true, config: { days: 14, filters: [], charts } },
] });
const show = (charts: Chart[], board = 1, lib = library(charts)) => render(
  <Dashboards library={lib} board={lib.dashboards[board]} range={range} days={30} missing={false} />);

let replies: (url: string, init: RequestInit) => { status?: number; body: unknown };
const calls = () => vi.mocked(fetch).mock.calls.map(([url, init]) => ({
  url: String(url), method: init?.method, headers: init?.headers as Record<string, string>, body: init?.body ? JSON.parse(String(init.body)) : null }));
beforeEach(() => {
  replies = () => ({ body: answer() });
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
    const { status = 200, body } = replies(url, init);
    return new Response(JSON.stringify(body), { status });
  }));
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new Event("close")); };
});
afterEach(() => { vi.unstubAllGlobals(); vi.clearAllMocks(); });

it("keeps an unpriced cost apart from a free one, and says what was left out", async () => {
  replies = () => ({ body: answer({ measure: "cost", aggregation: "sum", unit: "usd", total: { value: null, samples: 3, unpriced: 3 } }) });
  const first = show([chart({ query: { measure: "cost" } })]);
  expect(await screen.findByText("Unpriced")).toBeVisible();
  expect(screen.getByText(/3 unpriced calls excluded/)).toBeVisible();
  first.unmount();
  replies = () => ({ body: answer({ measure: "cost", aggregation: "sum", unit: "usd", total: { value: 0, samples: 3, unpriced: 0 } }) });
  show([chart({ query: { measure: "cost" } })]);
  expect(await screen.findByText("$0")).toBeVisible();
});

it("reads every series of a line chart from the keyboard and in a table", async () => {
  replies = () => ({ body: answer({ measure: "failure_rate", aggregation: "rate", unit: "ratio", bucket: "day", buckets,
    groups: { total: 6, shown: 2, in_other: 4 }, series: [by("billing", .5, [.5, null, .25]), by("support", .1, [.1, .1, .1]),
      { ...by("", .2, [.2, .2, .2]), other: true, group: [] }] }) });
  show([chart({ type: "line", query: { measure: "failure_rate", bucket: "day", group_by: [{ dimension: "agent" }] } })]);
  const slider = await screen.findByRole("slider");
  fireEvent.keyDown(slider, { key: "ArrowLeft" });
  expect(slider).toHaveAttribute("aria-valuetext", "Jan 2, Other (4) 20%, support 10%, billing No data");
  expect(screen.getByText(/Other combines 4 more groups · Edges of the range are partial/)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Show table: Volume" }));
  expect(screen.getByRole("row", { name: "Jan 3 · Partial 25% 10% 20%" })).toBeVisible();
});

it("asks for the dashboard's range and filters with the chart's own", async () => {
  show([chart({ query: { measure: "traces", filters: [{ dimension: "environment", op: "is", values: ["prod"] }] } })]);
  await screen.findByText("12");
  fireEvent.click(screen.getByRole("button", { name: "+ Filter" }));
  fireEvent.change(screen.getByLabelText("Value"), { target: { value: "billing" } });
  fireEvent.click(screen.getByRole("button", { name: "Add" }));
  await waitFor(() => expect(calls().at(-1)!.body).toEqual({ measure: "traces", ...range, filters: [
    { dimension: "agent", op: "is", values: ["billing"] }, { dimension: "environment", op: "is", values: ["prod"] }] }));
  expect(screen.getByRole("button", { name: "Save for everyone" })).toBeEnabled();
});

it("refuses another workspace's answer", async () => {
  replies = () => ({ body: answer({ project_id: "p2" }) });
  show([chart()]);
  expect(await screen.findByRole("alert")).toHaveTextContent("Workspace changed");
});

it("arranges, removes and saves charts against the revision it opened", async () => {
  replies = (url) => url.startsWith("/api/dashboards") ? { body: { id: "d1" } } : { body: answer() };
  show([chart(), chart({ id: "c2", title: "Second" }), chart({ id: "c3", title: "Third" })]);
  fireEvent.click(screen.getByRole("button", { name: "Edit" }));
  fireEvent.click(screen.getByRole("button", { name: "Move Second earlier" }));
  fireEvent.click(screen.getByRole("button", { name: "Remove Third" }));
  fireEvent.click(screen.getByRole("button", { name: "Save for everyone" }));
  await waitFor(() => expect(router.refresh).toHaveBeenCalled());
  const saved = calls().find(c => c.method === "PUT")!;
  expect(saved.url).toBe("/api/dashboards/d1");
  expect(saved.headers["X-Expected-Project"]).toBe("p1");
  expect(saved.body).toMatchObject({ name: "Ours", revision: 3, config: { days: 30, charts: [{ id: "c2" }, { id: "c1" }] } });
});

it("keeps the edits when someone else saved first, and offers a copy", async () => {
  replies = (url, init) => !url.startsWith("/api/dashboards") ? { body: answer() } : init.method === "PUT"
    ? { status: 409, body: { detail: "Someone else changed this dashboard." } } : { status: 201, body: { id: "d2" } };
  show([chart(), chart({ id: "c2", title: "Second" })]);
  fireEvent.click(screen.getByRole("button", { name: "Edit" }));
  fireEvent.click(screen.getByRole("button", { name: "Remove Second" }));
  fireEvent.click(screen.getByRole("button", { name: "Save for everyone" }));
  fireEvent.click(await screen.findByRole("button", { name: "Save mine as a copy" }));
  await waitFor(() => expect(router.push).toHaveBeenCalledWith("/trends?view=dashboards&board=d2", { scroll: false }));
  expect(calls().find(c => c.method === "POST" && c.url === "/api/dashboards")!.body)
    .toMatchObject({ name: "Ours copy", config: { charts: [{ id: "c1" }] } });
});

it("saves the starter as a new dashboard and hides editing from a reader", async () => {
  replies = (url) => url.startsWith("/api/dashboards") ? { status: 201, body: { id: "d9" } } : { body: answer() };
  const first = show([chart()], 0);
  fireEvent.click(screen.getByRole("button", { name: "Customize" }));
  fireEvent.click(screen.getByRole("button", { name: "Save dashboard" }));
  await waitFor(() => expect(calls().some(c => c.url === "/api/dashboards" && c.method === "POST")).toBe(true));
  first.unmount();
  show([chart()], 0, library([chart()], false));
  await screen.findByText("12");
  expect(screen.queryByRole("button", { name: /Customize|New dashboard/ })).toBeNull();
});

it("adds a chart from the editor and blocks one that would mislead", async () => {
  show([]);
  fireEvent.click(screen.getByRole("button", { name: "Add chart" }));
  const editor = within(screen.getByRole("dialog"));
  fireEvent.click(editor.getByRole("button", { name: "Bars" }));
  expect(editor.getByRole("alert")).toHaveTextContent("can’t stack");
  expect(editor.getByRole("button", { name: "Add chart" })).toBeDisabled();
  fireEvent.click(editor.getByRole("button", { name: "Table" }));
  await act(async () => { fireEvent.click(editor.getByRole("button", { name: "Add chart" })); });
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.getByRole("region", { name: "Failure rate by agent" })).toBeVisible();
});

it("turns every combination of choices into a chart the backend accepts", () => {
  const c = fit(chart({ type: "number", query: { measure: "traces", aggregation: "p95", bucket: "day",
    group_by: [{ dimension: "evaluator" }], filters: [{ dimension: "evaluator", op: "is", values: ["x"] }] } }));
  expect(c.query).toMatchObject({ aggregation: "count", bucket: "none", group_by: [], filters: [] });
  expect(fit(chart({ type: "line" })).query.bucket).toBe("auto");
  expect(fit(chart({ type: "table" })).query.group_by).toEqual([{ dimension: "agent" }]);
  expect(problem(fit(chart({ type: "bar", query: { measure: "traces", bucket: "day", group_by: [{ dimension: "model" }] } })))).toMatch(/stack/);
  expect(problem(fit(chart({ type: "bar", query: { measure: "cost", bucket: "day", group_by: [{ dimension: "model" }] } })))).toBeNull();
});

it("joins alternatives on one field and keeps a series' colour when others leave", () => {
  const one = addFilter([], { dimension: "agent", op: "is", values: ["a"] });
  const two = addFilter(one, { dimension: "agent", op: "is", values: ["b"] });
  expect(two.map(filterLabel)).toEqual(["Agent is a or b"]);
  expect(filterLabel({ dimension: "metadata", key: "plan", op: "is_not", values: [""] })).toBe("plan is set");
  const before = paint({}, ["a", "b", "c"]);
  expect(paint(before, ["c", "d"])).toEqual({ c: before.c, d: "s1" });
});
