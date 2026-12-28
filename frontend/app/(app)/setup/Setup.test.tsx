import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import SetupPage from "./page";
import { Setup } from "./Setup";

vi.mock("@/app/lib/auth", () => ({
  getMe: async () => ({ project_id: "p1", project_name: "Orders", ingest_keys: ["private-token"] }),
}));

const milestone = (name: string, sample: boolean | null = false) =>
  ({ name, first_at: "2026-01-31T10:00:00Z", sample });

beforeEach(() => vi.stubGlobal("fetch", vi.fn()));
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("Setup", () => {
  it("offers four steps, hides secrets and never turns a sample, count or snippet into progress", async () => {
    vi.mocked(fetch).mockResolvedValue(Response.json({
      project_id: "p1", traces: 34, failures: 3, cases: 2,
      milestones: [
        { ...milestone("first_trace_received", true), trace_id: "demo" },
        milestone("first_check_completed", true),
        milestone("source_failure_confirmed", true),
        milestone("first_trace_received", null),
      ],
    }));
    const { container } = render(await SetupPage());
    expect(await screen.findByText(/Waiting for a live trace/)).toBeVisible();
    const steps = within(screen.getByRole("list", { name: "Setup steps" }));
    expect(steps.getAllByRole("listitem")).toHaveLength(4);
    for (const name of ["Connect your agent", "See your first live trace", "Investigate your first failure", "Block it in CI"]) {
      expect(steps.getByRole("heading", { name })).toBeVisible();
    }
    expect(screen.getByRole("link", { name: "Explore demo" })).toHaveAttribute("href", "/demo");
    expect(screen.getByRole("link", { name: "Ingestion diagnostics" })).toHaveAttribute("href", "/settings/ingestion");
    expect(screen.getByRole("link", { name: "View failing traces" })).toHaveAttribute("href", "/traces?filter=failing");
    expect(container.innerHTML).not.toContain("private-token");
    expect(screen.getByText(/tracely\.observe/)).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "OpenTelemetry" }));
    expect(screen.getByText(/OTEL_EXPORTER_OTLP_TRACES_ENDPOINT/)).toBeVisible();
    // The workflow must reach the reader with GitHub's own ${{ }} intact.
    expect(screen.getByLabelText("GitHub workflow")).toHaveTextContent("TRACELY_KEY: ${{ secrets.TRACELY_KEY }}");
    expect(screen.queryByText(/Connected|Open first trace|Failure confirmed/)).toBeNull();
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it("updates after real ingestion, links to the first live run and stops polling", async () => {
    vi.useFakeTimers();
    vi.mocked(fetch)
      .mockResolvedValueOnce(Response.json({ milestones: [] }))
      .mockResolvedValueOnce(Response.json({ project_id: "p1", milestones: [
        { ...milestone("first_trace_received"), trace_id: "live" },
        milestone("first_check_completed"), milestone("source_failure_confirmed"),
      ] }));
    render(<Setup projectId="p1" />);
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(screen.getByText(/Waiting for a live trace/)).toBeVisible();
    await act(() => vi.advanceTimersByTimeAsync(5000));
    expect(screen.getByText("Connected")).toBeVisible();
    expect(screen.getByRole("link", { name: "Open first trace" })).toHaveAttribute("href", "/traces/live");
    expect(screen.getByText(/First evaluation complete/)).toBeVisible();
    expect(screen.getByText("Failure confirmed")).toBeVisible();
    await act(() => vi.advanceTimersByTimeAsync(15_000));
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it("handles a different workspace or unavailable backend without inventing progress", async () => {
    const milestones = [milestone("first_trace_received")];
    vi.mocked(fetch)
      .mockResolvedValueOnce(Response.json({ project_id: "other", milestones }))
      .mockResolvedValueOnce(Response.json({}, { status: 503 }))
      .mockResolvedValueOnce(Response.json({ project_id: "p1", milestones }));
    render(<Setup projectId="p1" />);
    expect(await screen.findByText(/Couldn’t check/)).toBeVisible();
    expect(screen.queryByText("Connected")).toBeNull();
    await act(async () => fireEvent.click(screen.getByText("Retry")));
    expect(screen.getByText(/Couldn’t check/)).toBeVisible();
    fireEvent.click(screen.getByText("Retry"));
    expect(await screen.findByText("Connected")).toBeVisible();
    expect(screen.getByRole("link", { name: "Browse traces" })).toHaveAttribute("href", "/traces");
    expect(screen.queryByText("Open first trace")).toBeNull();
  });
});
