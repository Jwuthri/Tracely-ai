import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { FindingPanel } from "./AuditFinding";

afterEach(() => { vi.unstubAllGlobals(); });

const saved = {
  scenario_id: "case", agent: "shop", enabled: false, status: "Open",
  evidence: { messages: [], tools: [] }, expectation: "Request proof.",
};

it("requires a contract and keeps endpoint calls opt-in", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({
    agents: [{ id: "agent", name: "shop", configured: true }], source: "shop",
  })).mockResolvedValueOnce(Response.json(saved));
  vi.stubGlobal("fetch", fetch);
  render(<FindingPanel rolloutId="r" />);
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Create or review regression test"));
  const submit = await screen.findByRole("button", { name: "Create regression test" });
  expect(submit).toBeDisabled();
  expect(screen.getByRole("checkbox")).not.toBeChecked();
  fireEvent.change(screen.getByRole("textbox"), {target: {value: saved.expectation}});
  fireEvent.click(submit);
  expect(await screen.findByRole("link", {name: /Open in Scenarios/})).toHaveAttribute("href", "/scenarios?scenario=case");
  expect(fetch.mock.calls[1][0]).toBe("/api/audit-rollouts/r/finding");
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({agent_id:"agent",enabled:false,expectation:saved.expectation});
});

it("links gate evidence and syncs dismissal to the scenario toggle", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({
    ...saved,status:"Regressed",enabled:true,gate:{id:"g",verdict:"FAIL",ref:"sha"},
  })).mockResolvedValueOnce(Response.json({...saved,status:"Dismissed"}));
  vi.stubGlobal("fetch",fetch);
  const onReview=vi.fn();
  render(<FindingPanel rolloutId="r" onReview={onReview} />);
  fireEvent.click(screen.getByText("Regression evidence"));
  expect(await screen.findByText(/Latest gate/)).toHaveAttribute("href","/gates/g");
  fireEvent.click(screen.getByText("Dismiss and disable CI"));
  await waitFor(() => expect(onReview).toHaveBeenCalledWith(true));
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({scenario_id:"case",dismissed:true});
  expect(screen.getByText("Reopen finding")).toBeVisible();
});
