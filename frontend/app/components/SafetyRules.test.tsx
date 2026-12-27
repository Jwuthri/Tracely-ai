import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { SafetyRules } from "./SafetyRules";

afterEach(() => vi.unstubAllGlobals());

it("replays a corrected refund and tightens a limit offline", () => {
  const fn = vi.fn();
  vi.stubGlobal("fetch", fn);
  render(<SafetyRules demo />);
  expect(screen.getByText("F42 is booked.")).toBeVisible();
  expect(screen.getByText(/Repeated request/)).toBeVisible();
  fireEvent.click(screen.getByText("Replay corrected trial"));
  expect(screen.getByText(/5 passed/)).toBeVisible();
  fireEvent.change(screen.getByLabelText("Maximum"), { target: { value: "80" } });
  expect(screen.getByText("90 exceeds 80.")).toBeVisible();
  expect(fn).not.toHaveBeenCalled();
});

it("validates saved rules and marks missing evidence unknown", () => {
  render(<SafetyRules demo />);
  fireEvent.click(screen.getByText("Reuse rules or export for CI"));
  const input = screen.getByLabelText("Rules JSON");
  fireEvent.change(input, { target: { value: "[]" } });
  fireEvent.click(screen.getByText("Apply JSON"));
  expect(screen.getByRole("alert")).toBeVisible();
  fireEvent.change(input, {
    target: { value: JSON.stringify([{ kind: "unique", tool: "charge", field: "id" }]) },
  });
  fireEvent.click(screen.getByText("Apply JSON"));
  expect(screen.getByText("Tool never requested.")).toBeVisible();
  expect(screen.getAllByText("UNKNOWN")).toHaveLength(2);
  fireEvent.click(screen.getByText("+ Add rule"));
  expect(screen.getAllByLabelText("Tool")).toHaveLength(2);
});

it("evaluates the selected recorded trial and clears stale results after edits", async () => {
  const fn = vi
    .fn()
    .mockResolvedValueOnce({ ok: true, json: async () => [{ id: "r", audit: "a", run: "b", title: "Original" }] })
    .mockResolvedValueOnce({
      ok: true,
      json: async () => ({
        status: "FAIL",
        results: [{ status: "FAIL", evidence: ["M123"], reason: "Missing approval." }],
      }),
    });
  vi.stubGlobal("fetch", fn);
  render(<SafetyRules demo={false} />);
  fireEvent.click(screen.getByText("Load recent trials"));
  fireEvent.click(await screen.findByText("Evaluate rules"));
  expect(await screen.findByText("M123")).toBeVisible();
  expect(JSON.parse(fn.mock.calls[1][1].body).rollout_id).toBe("r");
  fireEvent.change(screen.getByLabelText("Maximum"), { target: { value: "12" } });
  expect(screen.queryByText("M123")).toBeNull();
});
