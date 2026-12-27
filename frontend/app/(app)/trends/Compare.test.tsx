import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { getAgentMetrics, getVersionMetrics, type VersionMetrics } from "@/app/lib/trends";
import { Compare, CompareRangeLink } from "./Compare";
import Page from "./page";

const push = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push }),
  useSearchParams: () => new URLSearchParams(location.search),
}));
vi.mock("@/app/lib/trends", () => ({ getAgentMetrics: vi.fn(), getVersionMetrics: vi.fn() }));
vi.mock("@/app/lib/api", () => ({}));

const base = { traces: 100, failures: 2, errors: 1, p50: 100, p95: 700, tokens: 300 };
const agents = ["writer", "editor"].map(slug => ({ ...base, agent_id: slug, slug }));
const versions: VersionMetrics[] = [
  { ...base, version_id: "v3", version: "next", evaluated: 20, priced: 10, cost: .012, errors: 3,
    latest_trace: "fresh", failing_trace: "bad", gate: { id: "g", status: "FAIL" }, p95: 900 },
  { ...base, version_id: "v2", version: "stable", evaluated: 50, priced: 50, cost: .05,
    latest_trace: "old", failing_trace: "old", gate: null },
  { ...base, version_id: "v1", version: "legacy", evaluated: 0, priced: 0, cost: null, failures: 0,
    latest_trace: "first", failing_trace: null, gate: null },
];
const props = { agents, versions, agentId: "writer", days: 7, now: "2026-01-07T12:30:00.000Z" };
const cells = (name: string) => within(screen.getByRole("row", { name: new RegExp(name) }))
  .getAllByRole("cell").map(cell => cell.textContent);

describe("comparing versions of one agent", () => {
  it("uses each version's graded and priced samples, with direct trace and gate evidence", () => {
    render(<Compare {...props} />);
    expect(cells("Evaluated")).toEqual(["50", "20", "−30"]);
    expect(cells("Eval coverage")).toEqual(["50%", "20%", "−30 pp"]);
    expect(cells("Failure rate")).toEqual(["4%", "10%", "+6 pp"]);
    expect(cells("Error rate")).toEqual(["1%", "3%", "+2 pp"]);
    expect(cells("p95 latency")).toEqual(["700ms", "900ms", "+200ms"]);
    expect(cells("Cost / priced trace")).toEqual(["$0.001", "$0.0012", "+$0.0002"]);
    expect(screen.getByRole("link", { name: /Latest failure/ })).toHaveAttribute("href", "/traces/bad");
    expect(screen.getByRole("link", { name: /Latest trace · failed/ })).toHaveAttribute("href", "/traces/old");
    expect(screen.getByRole("link", { name: /CI gate · FAIL/ })).toHaveAttribute("href", "/gates/g");
    expect(screen.getByText(/Fewer than 30/)).toBeVisible();
  });

  it("keeps versions distinct, synchronizes swaps and preserves the pair on range changes", () => {
    render(<Compare {...props} />);
    const [agent, a, b] = screen.getAllByRole("combobox");
    expect(within(a).getByRole("option", { name: "next" })).toBeDisabled();
    expect(b).toHaveValue("v3");
    fireEvent.click(screen.getByRole("button", { name: "Swap" }));
    expect(cells("Failure rate")).toEqual(["10%", "4%", "−6 pp"]);
    expect(location.search).toBe("?view=compare&days=7&mode=versions&agent=writer&a=v3&b=v2");
    render(<CompareRangeLink href="/trends?view=compare&days=30">30d</CompareRangeLink>);
    expect(screen.getByRole("link", { name: "30d" })).toHaveAttribute("href",
      "/trends?view=compare&days=30&mode=versions&agent=writer&a=v3&b=v2");
    fireEvent.change(b, { target: { value: "v1" } });
    expect(cells("Failure rate")).toEqual(["10%", "—", "—"]);
    expect(cells("Cost / priced trace")).toEqual(["$0.0012", "—", "—"]);
    expect(cells("Eval coverage")).toEqual(["20%", "0%", "−20 pp"]);
    fireEvent.change(agent, { target: { value: "editor" } });
    expect(push).toHaveBeenCalledWith("/trends?view=compare&days=7&mode=versions&agent=editor", { scroll: false });
  });

  it("loads a shared pair for the selected agent only, even in a single-agent workspace", async () => {
    vi.mocked(getAgentMetrics).mockResolvedValue(agents.slice(1));
    vi.mocked(getVersionMetrics).mockResolvedValue(versions);
    const page = await Page({ searchParams: Promise.resolve({
      view: "compare", mode: "versions", days: "30", agent: "editor", a: "v1", b: "v2",
    }) });
    const dashboard = page.props.children[2];
    render(await dashboard.type(dashboard.props));
    expect(getVersionMetrics).toHaveBeenCalledWith("editor", 30);
    expect(cells("Evaluated")).toEqual(["0", "50", "+50"]);
    expect(screen.getByRole("link", { name: "Agents" })).toHaveAttribute("href", "/trends?view=compare&days=30");
  });

  it("never silently replaces stale selections or invents a missing version", () => {
    const { rerender } = render(<Compare {...props} initialA="stale" initialB="v2" />);
    expect(screen.getByRole("status")).toHaveTextContent(/selection is unavailable/);
    expect(screen.queryByRole("table")).toBeNull();
    rerender(<Compare {...props} versions={versions.slice(0, 1)} />);
    expect(screen.getByRole("status")).toHaveTextContent(/Only next was observed/);
    rerender(<Compare {...props} versions={[]} />);
    expect(screen.getByRole("status")).toHaveTextContent(/No distinct versions/);
    expect(screen.queryByRole("table")).toBeNull();
  });
});
