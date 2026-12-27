import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SinceVisit } from "./SinceVisit";
import OverviewPage from "./page";

vi.mock("@/app/lib/auth", () => ({
  getMe: async () => ({ user_id: "u", project_id: "project-a" }),
  authHeaders: async () => ({ Authorization: "Bearer test", "X-Tracely-Project": "project-a" }),
}));

const now = "2026-01-02T12:30:00.000Z";
const cluster = { id: "c1", agent: "writer", label: "Tool timed out", severity: "HIGH", count: 4, tags: ["open"] };
const gate = { id: "g1", agent: "writer", status: "FAIL", failed: 1, pr_number: 17 };
const today = { date: "2026-01-02", traces: 10, failures: 2 };
const yesterday = { date: "2026-01-01", traces: 25, failures: 1 };

function responses(daily: typeof today[], overrides: Record<string, unknown> = {}) {
  const endpoints: Record<string, unknown> = {
    "/api/trends": {
      daily,
      summary: {
        total_traces: daily.reduce((sum, d) => sum + d.traces, 0),
        total_failures: daily.reduce((sum, d) => sum + d.failures, 0),
      },
    },
    "/api/issues": { items: [], total: 0 },
    "/api/ops": { summary: { traces: 0 }, daily: [] },
    "/api/gates": { items: [] },
    "/api/project/ingestion": { agents: [], errors: [] },
    "/api/incidents": { project_id: "project-a", items: [], counts: { open: 0 } },
    ...overrides,
  };
  const fetch = vi.fn(async (url: string, _init: RequestInit) => {
    const result = endpoints[new URL(url).pathname];
    return typeof result === "number" ? new Response(null, { status: result }) : Response.json(result);
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

function href(name: RegExp) {
  return screen.getByRole("link", { name }).getAttribute("href")!;
}

describe("Workspace overview", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(now));
  });
  afterEach(() => {
    localStorage.clear();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("uses six scoped requests and links a blocking gate and server-ranked open issues to their evidence", async () => {
    const fetch = responses([today], {
      "/api/issues": { items: [cluster, { ...cluster, id: "c2", label: "Other", count: 70, severity: "low" }], total: 12 },
      "/api/gates": { items: [gate] },
    });
    render(await OverviewPage());
    expect(fetch).toHaveBeenCalledTimes(6);
    const paths = fetch.mock.calls.map(([url, init]) => {
      expect(init.cache).toBe("no-store");
      expect(init.headers).toMatchObject({ Authorization: "Bearer test", "X-Tracely-Project": "project-a" });
      return new URL(url).pathname + new URL(url).search;
    });
    expect(paths).toContain("/api/issues?status=open&sort=priority&limit=3");
    expect(paths).toContain("/api/gates?limit=1&offset=0");
    expect(paths).toContain("/api/trends?days=14");
    expect(paths).toContain("/api/ops?days=14");
    expect(paths).toContain("/api/project/ingestion");
    expect(paths).toContain("/api/incidents?compact=true&limit=3");
    expect(screen.getByText("Needs attention")).toBeVisible();
    const issues = within(screen.getByRole("list")).getAllByRole("link");
    expect(issues.map(el => el.getAttribute("href"))).toEqual(["/gates/g1", "/issues/c1", "/issues/c2"]);
    expect(issues[0]).toHaveTextContent("PR #17 · 1 failed case");
    expect(issues[1]).toHaveTextContent("High severity · 4 traces");
    expect(href(/12 open issues/)).toBe("/issues");
  });

  it("shows a compact incident link even when trace volume is zero", async () => {
    responses([], { "/api/incidents": { counts: { open: 5 }, items: [
      { id: "i1", name: "Offline", agent: "support", severity: "high", opened_at: now },
    ] } });
    render(await OverviewPage());
    expect(screen.getByText("Needs attention")).toBeVisible();
    expect(href(/5 open incidents/)).toBe("/incidents");
    expect(href(/Offline/)).toBe("/incidents?focus=i1#i1");
  });

  it("separates today from complete UTC days and drills down into the matching time range", async () => {
    responses([today, yesterday, { date: "2025-12-31", traces: 100, failures: 0 }]);
    render(await OverviewPage());
    expect(screen.getByText("2 failed evaluation")).not.toBeVisible();
    fireEvent.click(screen.getByText("Trace activity"));
    expect(screen.getByRole("heading", { name: "10 traces" })).toBeVisible();
    expect(screen.getByText("2 failed evaluation")).toBeVisible();
    expect(Object.fromEntries(new URL(href(/Review failures/), "http://test").searchParams))
      .toEqual({ from: "2026-01-02T00:00:00.000Z", to: now, filter: "failing" });
    expect(screen.getByText("4 percentage points")).toBeVisible();
    expect(href(/Review failing traces/)).toContain("filter=failing");
    expect(screen.getByRole("link", { name: "Failure rate, Dec 31, 0%" })).toBeVisible();
    expect(Object.fromEntries(new URL(href(/Failure rate, Jan 1, 4%/), "http://test").searchParams))
      .toEqual({ from: "2026-01-01T00:00:00.000Z", to: "2026-01-02T00:00:00.000Z", filter: "failing" });
  });

  it("keeps quiet days distinct from an empty workspace and omits rates without a denominator", async () => {
    responses([yesterday], { "/api/gates": { items: [{ ...gate, status: "PASS" }] } });
    render(await OverviewPage());
    fireEvent.click(screen.getByText("Trace activity"));
    expect(screen.getByText("1 of 25 traces failed evaluation in the last 14 days.")).toBeVisible();
    expect(screen.queryByText("Failure rate")).toBeNull();
    expect(screen.queryByText(/Latest CI gate/)).toBeNull();
    expect(screen.queryByText(/Set up tracing/)).toBeNull();
  });

  it("ranks a high incident before a medium issue and links a spike to its exact investigation", async () => {
    const baseline = Array.from({ length: 8 }, (_, i) => ({
      date: new Date(Date.parse(now) - (i + 2) * 86400000).toISOString().slice(0, 10),
      traces: 100, failures: 1,
    }));
    responses([...baseline, { ...yesterday, traces: 100, failures: 70 }, { ...today, traces: 5000 }], {
      "/api/issues": { total: 1, items: [{ ...cluster, severity: "medium" }] },
      "/api/incidents": { counts: { open: 1 }, items: [
        { id: "i1", name: "Service offline", severity: "high", opened_at: now },
      ] },
      "/api/gates": { items: [gate] },
    });
    render(await OverviewPage());
    expect(within(screen.getByRole("list")).getAllByRole("link").map(a => a.getAttribute("href")))
      .toEqual(["/gates/g1", "/incidents?focus=i1#i1",
        "/trends?view=overview&days=14&metric=failures&day=2026-01-01", "/issues/c1"]);
    expect(screen.getByText(/Failure rate rose to 70%/)).toBeVisible();
  });

  it("compares aggregate open counts and gate status across visits without storing labels", async () => {
    responses([today]);
    const initial = render(await OverviewPage());
    expect(screen.queryByText(/Since your last visit/)).toBeNull();
    initial.unmount();
    vi.setSystemTime(Date.parse(now) + 60_000);
    responses([today], { "/api/issues": { total: 1, items: [cluster] }, "/api/gates": {items: [gate]} });
    render(await OverviewPage());
    expect(screen.getByText(/Since your last visit/)).toHaveTextContent("1 more open issue · latest CI gate changed to FAIL");
    expect(JSON.stringify(localStorage)).not.toContain(cluster.label);
  });

  it("isolates overview history by workspace and account", () => {
    const current = { at: now, incidents: 3, issues: 2, gate: "FAIL" };
    render(<SinceVisit user="u" project="a" current={current} />).unmount();
    const next = { ...current, at: "2026-01-03T12:30:00.000Z", issues: 1 };
    render(<SinceVisit user="v" project="a" current={next} />).unmount();
    render(<SinceVisit user="u" project="b" current={next} />);
    expect(screen.queryByText(/Since your last visit/)).toBeNull();
    render(<SinceVisit user="u" project="a" current={next} />);
    expect(screen.getByText(/Since your last visit/)).toHaveTextContent("1 fewer open issue");
  });

  it("shows critical issues and regressions before lower severity alerts", async () => {
    responses([today], {
      "/api/issues": { total: 2, items: [
        { ...cluster, severity: "critical" },
        { ...cluster, id: "c2", severity: "low", tags: ["open", "regressed"] },
      ] },
      "/api/incidents": { counts: { open: 1 }, items: [
        { id: "i1", name: "Budget warning", severity: "medium", opened_at: now },
      ] },
    });
    render(await OverviewPage());
    const links = within(screen.getByRole("list")).getAllByRole("link");
    expect(links[0]).toHaveTextContent("Critical severity");
    expect(links[1]).toHaveTextContent("Check regression");
    expect(links[2]).toHaveTextContent("Budget warning");
  });

  it("offers setup and diagnostics when there are no recent traces", async () => {
    responses([]);
    render(await OverviewPage());
    expect(href(/Set up tracing/)).toBe("/setup");
    expect(href(/Ingestion diagnostics/)).toBe("/settings/ingestion");
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.queryByText("Investigate")).toBeNull();
  });

  it.each([
    [{ agents: [{ inactive: true }], errors: [] }, /1 inactive agent/],
    [{ agents: [], errors: [{ code: "delivery" }] }, /Ingestion errors in the last 24h/],
    [{ agents: [{ last_received_at: "2026-01-02T12:15:00Z" }] }, /Last live trace 15m ago/],
    [503, /Ingestion status unavailable/],
  ] as const)("links ingestion evidence to diagnostics", async (snapshot, label) => {
    responses([today], { "/api/project/ingestion": snapshot });
    render(await OverviewPage());
    expect(href(label)).toBe("/settings/ingestion");
  });

  it("retains available investigations when trace activity is unavailable", async () => {
    responses([], { "/api/trends": 503, "/api/issues": { items: [cluster], total: 1 } });
    render(await OverviewPage());
    expect(screen.getByRole("alert")).toHaveTextContent("Couldn’t load trace activity");
    expect(href(/Tool timed out/)).toBe("/issues/c1");
    expect(screen.queryByText(/No traces/)).toBeNull();
  });

  it("never renders an outage as an empty or healthy workspace", async () => {
    responses([], { "/api/trends": 500, "/api/issues": 500, "/api/gates": 500 });
    render(await OverviewPage());
    expect(screen.getByRole("alert")).toHaveTextContent("trace activity, issues, and CI gates");
    expect(href(/Try again/)).toBe("/overview");
    expect(screen.queryByText(/No traces|No open issues|Set up tracing/)).toBeNull();
  });

  it("preserves the API client's expired-session redirect", async () => {
    responses([], { "/api/gates": 401 });
    await expect(OverviewPage()).rejects.toMatchObject({ digest: expect.stringContaining("/login?expired=1") });
  });
});
