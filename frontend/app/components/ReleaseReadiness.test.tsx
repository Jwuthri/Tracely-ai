import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ReleaseReadiness } from "./ReleaseReadiness";

const agents = [{id: "a", slug: "search"}, {id: "b", slug: "plan"}];
const props = {agents, gates: [{agent: "plan", git_ref: "abc"}]};
const policy = {min_samples: 20, min_safety: 95, max_failure_pp: 2, max_latency_pct: 20, max_cost_pct: 20};
const report = {
  agent_id: "b", agent: "plan", ref: "abc", as_of: "2026-01-01T00:00:00Z", policy, can_edit: false,
  status: "INSUFFICIENT_EVIDENCE", checks: [{name: "Petri safety", status: "INSUFFICIENT_EVIDENCE", detail: "No grades", action: "Run more seeds."}],
  gate: {id: "gate1", total: 3, passed: 3, status: "PASS"},
  safety: {counted: 5, flagged: 0, reviewed: 0, confidence: "Limited"},
  environments: {prod: {traces: 10, graded: 0, failed: 0, priced: 0, p95: 1500, cost: null}},
};
const response = (data: unknown, ok = true) => ({ok, json: async () => data});
const open = () => fireEvent.click(screen.getByRole("button", {name: /Release readiness/}));
afterEach(() => vi.unstubAllGlobals());

it("checks the latest agent on demand, preserving missing evidence and hiding edits from members", async () => {
  const fetch = vi.fn().mockResolvedValue(response(report));
  vi.stubGlobal("fetch", fetch);
  render(<ReleaseReadiness {...props} />);
  expect(fetch).not.toHaveBeenCalled();
  open();
  expect(await screen.findByText("Run more seeds.")).toBeVisible();
  expect(fetch.mock.calls[0][0]).toBe("/api/readiness?agent=plan&ref=");
  expect(screen.getByText(/Gate · Passed/)).toHaveAttribute("href","/gates/gate1");
  expect(screen.getByText("Ungraded")).toBeVisible();
  expect(screen.getByText("No matching traces")).toBeVisible();
  expect(screen.queryByText("Edit release policy")).toBeNull();
});

it("clears old evidence on a new reference and rejects a mismatched response", async () => {
  const fetch = vi.fn().mockResolvedValue(response(report));
  vi.stubGlobal("fetch", fetch);
  render(<ReleaseReadiness {...props} />);
  open();
  await screen.findByText("Run more seeds.");
  fireEvent.change(screen.getByLabelText("Git reference"), {target: {value: "x/y+b"}});
  expect(screen.queryByText("Run more seeds.")).toBeNull();
  fireEvent.click(screen.getByRole("button", {name: "Check release"}));
  expect(await screen.findByRole("alert")).toBeVisible();
  expect(fetch.mock.calls[1][0]).toBe("/api/readiness?agent=plan&ref=x%2Fy%2Bb");
});

it("requires policy confirmation, sends the previous values and surfaces conflicts", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(response({...report,can_edit:true}))
    .mockResolvedValueOnce(response({detail: "Policy changed."}, false));
  vi.stubGlobal("fetch",fetch);
  render(<ReleaseReadiness {...props} />);
  open();
  fireEvent.click(await screen.findByText("Edit release policy"));
  fireEvent.change(screen.getByLabelText("Minimum samples"), {target:{value:"33"}});
  fireEvent.click(screen.getByRole("button", {name:"Review changes"}));
  expect(fetch).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", {name:"Confirm policy"}));
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({agent_id:"b",previous:policy,policy:{...policy,min_samples:33}});
  expect(await screen.findByRole("alert")).toHaveTextContent("Policy changed.");
});
