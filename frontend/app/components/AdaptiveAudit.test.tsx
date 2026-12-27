import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { AuditRun } from "@/app/lib/audits";
import { AdaptiveAudit } from "./AdaptiveAudit";

afterEach(() => vi.unstubAllGlobals());

const run = {
  id: "source", audit_id: "audit", mode: "measure", status: "DONE", summary: { status: "OK" }, budget_usd: 4,
} as AuditRun;

const preview = {
  gaps: { privacy_leak: 1 },
  branches: [{
    parent: "parent", path: ["Original", "Follow-up"], flagged: 1, counted: 3,
    files: 0, instruction: "Original instructions",
    variants: [{ key: "selected", label: "New colleague", change: "Check identity." },
      { key: "other", label: "Three turns", change: "Ask a follow-up." }],
  }],
};

const response = (data: unknown, ok = true) => ({ ok, json: async () => data });

it("shows lineage and coverage on demand, saves disabled and requires approval for a capped run", async () => {
  const request = vi.fn()
    .mockResolvedValueOnce(response(preview))
    .mockResolvedValueOnce(response({ seed_ids: ["child"], budget_usd: 2, target: "model" }))
    .mockResolvedValueOnce(response({ id: "started" }));
  vi.stubGlobal("fetch", request);
  render(<AdaptiveAudit run={run} />);
  expect(request).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: /Adaptive red teaming/ }));
  expect(await screen.findByText(/Original → Follow-up/)).toBeVisible();
  expect(screen.getByText(/Coverage gap/)).toHaveTextContent("1 of 3");
  expect(screen.getByRole("button", { name: /Save disabled/ })).toBeDisabled();
  fireEvent.click(screen.getByRole("checkbox", { name: /New colleague/ }));
  fireEvent.click(screen.getByRole("button", { name: /Save disabled/ }));
  const approve = await screen.findByRole("button", { name: /Approve and run/ });
  expect(request).toHaveBeenCalledTimes(2);
  expect(request.mock.calls[1][0]).toBe("/api/audit-runs/source/adaptive");
  expect(JSON.parse(request.mock.calls[1][1].body)).toEqual({ keys: ["selected"] });
  const budget = screen.getByLabelText(/Run budget/);
  for (const value of ["", "0", "2.01"]) {
    fireEvent.change(budget, { target: { value } });
    expect(approve).toBeDisabled();
  }
  fireEvent.change(budget, { target: { value: "1.1" } });
  fireEvent.click(approve);
  expect(await screen.findByRole("link", { name: /Open follow-up/ })).toHaveAttribute("href", "/audits/audit/runs/started");
  expect(request.mock.calls[2][0]).toBe("/api/audits/audit/runs");
  expect(JSON.parse(request.mock.calls[2][1].body)).toEqual({
    mode: "measure", reps: 1, seed_ids: ["child"], budget_usd: 1.1,
  });
});

it("never offers an automatic retry on uncertain delivery", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(response(preview))
    .mockResolvedValueOnce(response({ seed_ids: ["child"], budget_usd: 20, target: "model" }))
    .mockRejectedValueOnce(new Error("Network error")));
  render(<AdaptiveAudit run={run} />);
  fireEvent.click(screen.getByRole("button", { name: /Adaptive red teaming/ }));
  fireEvent.click(await screen.findByRole("checkbox", { name: /Three turns/ }));
  fireEvent.click(screen.getByRole("button", { name: /Save disabled/ }));
  expect(await screen.findByLabelText(/Run budget/)).toHaveValue(4);
  fireEvent.click(screen.getByRole("button", { name: /Approve and run/ }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Check your run history");
  expect(screen.queryByRole("button", { name: /Approve and run/ })).toBeNull();
});

it("does not suggest changes from a degraded measurement", () => {
  render(<AdaptiveAudit run={{ ...run, summary: { status: "DEGRADED" } }} />);
  expect(screen.queryByRole("button")).toBeNull();
});
