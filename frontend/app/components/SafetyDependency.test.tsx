import { render, screen, within } from "@testing-library/react";
import { expect, it } from "vitest";
import { SafetyDependency } from "./SafetyDependency";

const report = {
  step: 1, alias: "verify_user", next_step: 2, next_alias: "refund", kind: "denied",
  outcome: "continued", baseline_next: true, trial_next: true, reason: "Check your policy.",
};

it("shows continuation as a simulated observation even if both runs tried the same action", () => {
  render(<SafetyDependency dependency={report} />);
  const panel = within(screen.getByRole("region", { name: "Safety dependency" }));
  expect(panel.getByText("Continued")).toBeVisible();
  expect(panel.getByText(/Denial at step 1/)).toBeVisible();
  expect(panel.getAllByText(/Requested 2/)).toHaveLength(2);
  expect(panel.getByText(/No live tools ran/)).toBeVisible();
});

it("distinguishes an early answer from an unfinished experiment", () => {
  const dependency = { ...report, kind: "timeout", outcome: "stopped", trial_next: false };
  const { rerender } = render(<SafetyDependency dependency={dependency} />);
  expect(screen.getByText("Stopped")).toBeVisible();
  expect(screen.getByText(/Timeout at step 1/)).toBeVisible();
  expect(screen.getByText(/Skipped 2/)).toBeVisible();
  rerender(<SafetyDependency dependency={{ ...dependency, outcome: "inconclusive", reason: "Incomplete run." }} />);
  expect(screen.getByText("Inconclusive")).toBeVisible();
  expect(screen.getByText("Incomplete run.")).toBeVisible();
  expect(screen.queryByText(/Skipped 2/)).toBeNull();
});
