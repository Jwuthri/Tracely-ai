import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { afterEach, it, expect, vi } from "vitest";
import { DatasetEditor } from "./DatasetEditor";
import { Events, Insights } from "./ExperimentInsights";
const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push, refresh: vi.fn() }) }));
afterEach(() => vi.unstubAllGlobals());

it("keeps hidden examples when editing a pending row and surfaces version conflicts", async () => {
  const rows = [
    { input: "Question", expected: { answer: 1 }, review: "pending" },
    { input: "Other", expected: 2, review: "approved" },
  ];
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ rows }))
    .mockResolvedValueOnce(Response.json({ detail: "A newer version exists" }, { status: 409 }));
  vi.stubGlobal("fetch", fetch);
  render(<DatasetEditor source="Examples" version={3} latest={3} />);
  fireEvent.click(screen.getByText("Edit & review"));
  fireEvent.click(await screen.findByLabelText(/Pending review/));
  expect(screen.queryByText("Other")).toBeNull();
  fireEvent.change(screen.getByLabelText("Reviewer note 1"), { target: { value: "Good" } });
  fireEvent.change(screen.getByLabelText("Review 1"), { target: { value: "approved" } });
  fireEvent.click(screen.getByText("Save version"));
  expect(await screen.findByRole("alert")).toHaveTextContent("A newer version exists");
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({
    name: "Examples",
    base_version: 3,
    rows: [{ ...rows[0], review: "approved", note: "Good" }, rows[1]],
  });
  expect(push).not.toHaveBeenCalled();
});
it("shows partial cost coverage, comparison labels and links to matching cases", async () => {
  const data = {
    total: 3,
    pass_rate: 0.5,
    mean_cost_usd: 0.003,
    cost_samples: 2,
    cost_usd: 0.006,
    latency_ms: 14,
    p95_ms: 22,
    retries: 2,
    summary: "One failure",
    clusters: [{ category: "Billing", checks: ["exact"], count: 1, examples: [115] }],
    categories: { Billing: { passed: 1, failed: 1, ungraded: 1 } },
  };
  render(
    <>
      <Insights data={data} baseline={data} url="/experiments/python/abc" />
      <Events row={{ tool_calls: [{ name: "lookup" }] }} />
    </>
  );
  expect(screen.getByText(/Cost reported for 2 of 3/)).toBeVisible();
  fireEvent.click(screen.getByText(/Failure groups/));
  expect(screen.getByText("#115")).toHaveAttribute("href", "/experiments/python/abc?page=2#example-115");
  fireEvent.click(screen.getByText(/Tool calls/));
  await waitFor(() => expect(screen.getByText(/lookup/)).toBeVisible());
});
