import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { CaseChecks } from "../CaseChecks";

const passed = { name: "tools", required: true, status: "PASS" };

test("compact mode says a changed prompt was not tested", () => {
  render(<CaseChecks compact detail={{
    checks: [passed, { name: "recording", required: true, status: "UNAVAILABLE", reason: "this prompt/model was not tested" }],
    execution: { mode: "recorded", diverged: ["gpt-5"], untested: ["gpt-5: system prompt changed"] },
  }} />);
  expect(screen.getByText(/this prompt\/model was not tested/)).toBeTruthy();
  expect(screen.queryByText(/despite a changed input/)).toBeNull();
});

test("compact mode shows a divergence that did not block", () => {
  render(<CaseChecks compact detail={{ checks: [passed], execution: { mode: "recorded", diverged: ["gpt-4o", "gpt-4o"] } }} />);
  expect(screen.getByText("Answered from the recording despite a changed input: gpt-4o")).toBeTruthy();
});
