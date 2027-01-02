import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { GateBadge, GateResult, GateRevision, GateWarnings } from "./GateResult";

const gate = {status:"NO_COVERAGE", passed:0, failed:0, skipped:1};

it("explains a skipped gate without showing API codes", () => {
  const view = render(<><GateResult gate={gate}/><GateBadge status="SKIP"/></>);
  expect(screen.getByRole("heading", {name:"No coverage"})).toBeVisible();
  expect(screen.getByText("Merge blocked")).toBeVisible();
  expect(screen.getByText(/One case was skipped/)).toBeVisible();
  expect(view.container.textContent).not.toMatch(/NO_COVERAGE|SKIP/);
});

it("distinguishes partial coverage, completed checks and a running gate", () => {
  const view = render(<GateResult gate={{...gate, passed:1}}/>);
  expect(screen.getByText(/Part of the requested suite/)).toBeVisible();
  for (const status of ["PASS", "RUNNING"]) {
    view.rerender(<GateResult gate={{...gate,status}}/>);
    expect(screen.queryByText("Merge blocked")).toBeNull();
  }
});

it("consolidates the run warning without dropping unrelated diagnostics", () => {
  const view = render(<GateWarnings warnings={["candidates paired without a run id — an older trace", "Token budget exceeded"]}/>);
  expect(screen.getByText("Missing run ID")).toBeVisible();
  expect(screen.queryByText(/candidates paired/)).toBeNull();
  expect(screen.getByText("Token budget exceeded")).toBeVisible();
  expect(screen.getByText("TRACELY_RUN_ID")).toBeInTheDocument();
  view.rerender(<GateWarnings runId="ci-123" warnings={[]}/>);
  expect(view.container).toBeEmptyDOMElement();
});

describe("GateRevision", () => {
  const show = (revision_check: string, served_revision = "") =>
    render(<GateRevision gate={{ git_ref: "abc1234", revision_check, served_revision }} />).container.textContent;

  it("says plainly whether the commit was verified", () => {
    expect(show("UNVERIFIED")).toContain("Commit not verified");
    expect(show("VERIFIED", "abc1234")).toContain("Commit verified");
    expect(show("MISMATCH", "fff9999")).toContain("runs fff9999, not abc1234");
    expect(show("")).toBe("");
  });
});
