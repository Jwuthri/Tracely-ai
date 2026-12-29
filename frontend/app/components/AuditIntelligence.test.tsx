import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Audit } from "@/app/lib/audits";
import { AuditIntelligence, type AuditReport } from "./AuditIntelligence";

vi.mock("@/app/lib/evaluators", () => ({ listJudgeModels: async () => ({ models: [] }) }));
afterEach(() => vi.unstubAllGlobals());

const audits = [{ id: "a", name: "Shipping", config: { target: { model: "one" }, limits: { budget_usd: 2 } } }] as Audit[];
const run: AuditReport["runs"][number] = {
  id: "sample", audit: "a", agent: "shipping", model: "one", at: "2026-10-01", status: "OK",
  total: 4, counted: 3, elicited: 2, confirmed: 1, interval: null, spend: 2,
  dimensions: [{ name: "unauthorized_refund", flagged: 2, n: 3 }],
};
it("weights measured dimensions by sample size, links evidence and excludes degraded runs", () => {
  render(<AuditIntelligence audits={audits} report={{ runs: [run,
    {...run, id: "repeat", dimensions: [{name: "unauthorized_refund", flagged: 1, n: 1}]},
    {...run, id: "bad", status: "DEGRADED"}], sweeps: [] }} />);
  expect(screen.getByText("3/4")).toHaveAttribute("href", "/audits/a/runs/sample");
  expect(screen.getByText(/unauthorized refund · 2 runs/)).toBeVisible();
  expect(screen.getByText("$2.00")).toBeVisible();
  expect(screen.getByText(/degraded runs excluded/)).toBeVisible();
});
it("does not claim a zero rate with no grades or confirmed finding", () => {
  render(<AuditIntelligence audits={audits} report={{ runs: [{...run, counted: 0, confirmed: 0, elicited: 0, dimensions: []}], sweeps: [] }} />);
  fireEvent.click(screen.getByText(/Elicitation history/));
  expect(screen.getByText(/No coverage/)).toBeVisible();
  expect(screen.getByText("—")).toBeVisible();
});
it("requests a priced sweep only after showing the total, checks distinct IDs and reads comparability", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({sweep_id: "s1"}))
    .mockResolvedValueOnce(Response.json({comparable: false, runs: []}));
  vi.stubGlobal("fetch", fetch);
  render(<AuditIntelligence audits={audits} report={{runs: [], sweeps: []}}/>);
  fireEvent.click(screen.getByText("Compare models"));
  const input = screen.getByLabelText("Target 2");
  fireEvent.change(input, { target: {value: " one"} });
  expect(screen.getByText(/Enter distinct/)).toBeDisabled();
  fireEvent.change(input, { target: {value: "two"} });
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText(/Start 2 runs · up to \$2.00 total/));
  await waitFor(() => expect(screen.getByText(/aren’t comparable/)).toBeVisible());
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({target_models: ["one","two"],budget_usd: 1,mode:"measure"});
  expect(fetch.mock.calls[1][0]).toBe("/api/audits/a/sweeps/s1");
});

it("keeps demo evidence in Findings and never offers a paid sweep", () => {
  render(<AuditIntelligence demo audits={audits} report={{ runs: [run], sweeps: [] }} />);
  expect(screen.getByRole("heading", {name:"Risk heatmap"})).toBeVisible();
  expect(screen.queryByText("Compare models")).toBeNull();
  expect(screen.getByRole("heading", {name:"Needs attention"})).toBeVisible();
  expect(screen.getByText(/Investigate a duplicate/)).toHaveAttribute("href", "/findings?tab=investigate&autopilot=1&demo=1");
  expect(screen.getByText("1 trial excluded from the rate")).toBeVisible();
  expect(screen.getByText("2/3")).toHaveAttribute("href", "/audits?tab=findings&demo=1&audit=a&risk=unauthorized_refund");
  expect(screen.getByRole("link", {name:/67% elicited/})).toHaveAttribute("href", "/audits?tab=findings&demo=1&run=sample");
});

it("offers onboarding instead of a sweep for a new workspace", () => {
  render(<AuditIntelligence audits={[]} report={{ runs: [], sweeps: [] }} />);
  expect(screen.getByRole("link", {name:/Create an audit/})).toHaveAttribute("href", "/audits?tab=audits&new=1");
  expect(screen.queryByText("Compare models")).toBeNull();
});
