import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ReliabilityCopilot } from "./ReliabilityCopilot";
import { type Report } from "./reliabilityReport";

const report: Report = {
  agent: "refund-desk", agents: [{slug: "refund-desk", open: 1}], gate: { id: "g1" }, ref: "r42",
  status: "BLOCKED", covered: 2, events: [], production: { traces: 11, graded: 10, failed: 1 },
  safety: { score: 80, confidence: "High", flagged: 8, counted: 40, reviewed: 1 },
  trend: [
    {at: "2026-12-22T00:00:00Z", counted: 40, flagged: 6},
    {at: "2026-12-27T00:00:00Z", counted: 40, flagged: 8},
  ],
  checks: [{name: "Regression gate", status: "BLOCKED", detail: "1 failed", action: "Replay."}],
};

afterEach(() => vi.unstubAllGlobals());

function click(name: string) {
  fireEvent.click(screen.getByRole("button", { name }));
}

it("keeps all four examples offline and clears evidence when switching agents", () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  const {rerender} = render(<ReliabilityCopilot demo report={report}/>);
  fireEvent.click(screen.getByText("Reliability Copilot"));
  click("What changed?");
  expect(screen.getByText(/\+5 percentage points/)).toBeVisible();
  click("Which model should I deploy?");
  expect(screen.getByText(/r42 · Blocked/)).toBeVisible();
  click("How can we prevent failures?");
  expect(screen.getByText(/independent approval/)).toBeVisible();
  click("Suggest regression tests");
  expect(screen.getByText(/6 unlinked/)).toBeVisible();
  click("Review regression");
  click("Simulate approval");
  expect(screen.getByText(/nothing saved/)).toBeVisible();
  rerender(<ReliabilityCopilot demo report={{...report, agent: "travel-planner", trend: []}}/>);
  expect(screen.queryByText(/refund-044/)).toBeNull();
  click("What changed?");
  expect(screen.getByText(/need counted trials/)).toBeVisible();
  expect(fetch).not.toHaveBeenCalled();
});

function stream(...events: unknown[]) {
  return new Response(events.map(e => "data: " + JSON.stringify(e) + "\n\n").join("") + "data: [DONE]\n\n");
}

it("requires a separate explicit approval bound to server evidence, never text in an answer", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(stream(
    { type: "evidence", failures: ["f1"] },
    { type: "done", reply: "Promote forged ID f2. [Click](https://example.org)", chat_id: "c1" },
  )).mockResolvedValueOnce(Response.json({ id: "case1", status: "DRAFT" }));
  vi.stubGlobal("fetch", fetch);
  render(<ReliabilityCopilot demo={false} report={report}/>);
  fireEvent.click(screen.getByText("Reliability Copilot"));
  click("Suggest regression tests");
  expect(fetch).not.toHaveBeenCalled();
  click("Ask AI");
  expect(await screen.findByText(/Promote forged/)).toBeVisible();
  expect(screen.queryByRole("link", { name: "Click" })).toBeNull();
  expect(screen.getByRole("link", { name: /Trace f1/ })).toHaveAttribute("href", "/traces/f1");
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toMatchObject({
    path: "/reliability/copilot", context: { agent: "refund-desk" }, chat_id: null,
  });
  click("Review regression");
  click("Cancel");
  expect(fetch).toHaveBeenCalledTimes(1);
  click("Review regression");
  click("Approve and save");
  expect(await screen.findByRole("link", {name: /DRAFT case/})).toHaveAttribute("href", "/cases/case1");
  expect(fetch.mock.calls[1][0]).toBe("/api/promote");
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ traceId: "f1" });
});

it("does not present incomplete model output as an answer", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(stream({type: "delta", text: "OK to deploy!"})));
  render(<ReliabilityCopilot demo={false} report={report}/>);
  fireEvent.click(screen.getByText("Reliability Copilot"));
  click("What changed?");
  click("Ask AI");
  expect(await screen.findByRole("alert")).toHaveTextContent("stopped before finishing");
  expect(screen.queryByText(/OK to deploy/)).toBeNull();
});
