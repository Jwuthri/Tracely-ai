import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { CostReport } from "@/app/lib/costs";
import { CostRecovery } from "./CostRecovery";

const refresh = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));

const range = { start: "2026-10-01T00:00:00Z", end: "2026-10-03T00:00:00Z" };
const costs: CostReport = {
  project_id: "scope", can_edit: true, days: 2, recovery: { ...range, can_apply: true },
  application: { reported_usd: 7, estimated_usd: 1, calls: 4, tokens: 500, unpriced_calls: 1 },
  evaluation: { estimated_usd: 0, unpriced_runs: 0 }, agents: [], models: [],
  month: { application_usd: 8, evaluation_usd: 0, budget_cents: 10000, forecast_usd: 100, unpriced: 1 },
};
const preview = {
  ...range, calls: 1, eligible: 1, usd: .25, month_usd: .25, preview: "a".repeat(64),
  models: [{ model: "personal", source: "workspace", input: 2, output: 3, calls: 1, usd: .25 }],
};

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

function open() {
  const view = render(<CostRecovery costs={costs} />);
  fireEvent.click(screen.getByText("Recover missing costs"));
  return view;
}

it("previews and confirms separately with the exact scope, then refreshes and loads history", async () => {
  const fetcher = vi.fn()
    .mockResolvedValueOnce(Response.json(preview))
    .mockResolvedValueOnce(Response.json({ ...preview, applied: true }))
    .mockResolvedValueOnce(Response.json([{ ...preview, id: "1", at: range.end, actor: "owner@test.local" }]));
  vi.stubGlobal("fetch", fetcher);
  open();
  expect(fetcher).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Preview estimates"));
  expect(await screen.findByText("personal")).toBeVisible();
  expect(fetcher).toHaveBeenCalledTimes(1);
  const req = fetcher.mock.calls[0][1];
  expect(req.headers["X-Expected-Project"]).toBe("scope");
  expect(JSON.parse(req.body)).toEqual({ ...range, action: "preview" });
  expect(screen.getByText(/3 → 4 of 4/)).toBeVisible();
  fireEvent.click(screen.getByText(/Apply estimates/));
  await waitFor(() => expect(refresh).toHaveBeenCalledTimes(1));
  expect(JSON.parse(fetcher.mock.calls[1][1].body)).toEqual({ ...range, action: "apply", confirmation: preview.preview });
  fireEvent.click(screen.getByText("Recovery history"));
  expect(await screen.findByText(/owner@test.local/)).toBeVisible();
  expect(fetcher.mock.calls[2][1].method).toBe("GET");
});

it("discards a stale preview and keeps preview-only stores read-only", async () => {
  const fetcher = vi.fn()
    .mockResolvedValueOnce(Response.json(preview))
    .mockResolvedValueOnce(new Response(null, { status: 409 }))
    .mockResolvedValueOnce(Response.json({ ...preview, preview: null }));
  vi.stubGlobal("fetch", fetcher);
  const view = open();
  fireEvent.click(screen.getByText("Preview estimates"));
  fireEvent.click(await screen.findByText(/Apply estimates/));
  expect(await screen.findByRole("alert")).toHaveTextContent("preview again");
  expect(screen.queryByText(/Apply estimates/)).toBeNull();
  view.rerender(<CostRecovery costs={{ ...costs, recovery: { ...range, can_apply: false } }} />);
  fireEvent.click(screen.getByText("Preview estimates"));
  expect(await screen.findByText("personal")).toBeVisible();
  expect(screen.queryByText(/Apply estimates/)).toBeNull();
  expect(refresh).not.toHaveBeenCalled();
});
