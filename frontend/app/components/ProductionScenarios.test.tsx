import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ProductionScenarios } from "./ProductionScenarios";

afterEach(() => vi.unstubAllGlobals());

const group = {
  title: "Tool failure during a refund", reasons: ["Tool failure"], agent_key: "s",
  instruction: "Use fictional data only.", ref: "reviewed",
  trace_ids: ["a", "b"], twin: "a", cases: [{id:"c", status:"PROMOTED", trace:"a"}], seeds: [],
};
const report = { scanned: 3, groups: [group], audits: [{id: "target", name:"Support", agent_key:"s"}] };

function open() {
  render(<ProductionScenarios />);
  fireEvent.click(screen.getByText("Suggest seeds from production"));
}

it("keeps the twin and save opt-in, with only an opaque reference sent to the server", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json(report))
    .mockResolvedValueOnce(Response.json({ audit: "target", enabled: false }));
  vi.stubGlobal("fetch", fetch);
  open();
  fireEvent.click(await screen.findByText(/Tool failure during a refund/));
  expect(screen.getByText(/1\/2 with promoted cases/)).toBeVisible();
  expect(screen.getByText(/PROMOTED case/)).toHaveAttribute("href","/cases/c");
  expect(screen.getByText("Trace 1 ↗")).toHaveAttribute("href","/traces/a");
  expect(screen.getByText(/Digital twin/)).toBeVisible();
  expect(screen.getByText("Save disabled seed")).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Destination audit"), { target: {value:"target"} });
  expect(fetch).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByText("Save disabled seed"));
  expect(await screen.findByText(/Seed off/)).toHaveAttribute("href","/audits/target");
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ ref: "reviewed", audit_id: "target" });
  expect(screen.queryByText("Save disabled seed")).toBeNull();
});

it("only filters out patterns fully covered by promoted cases", async () => {
  const groups = [
    {...group, trace_ids:["a"]},
    {...group, title:"Other", ref:"another", cases:[{id:"draft",status:"DRAFT",trace:"a"}]},
  ];
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(Response.json({...report, groups})));
  open();
  fireEvent.click(await screen.findByText("Only regression gaps"));
  expect(screen.queryByText(/Tool failure during a refund/)).toBeNull();
  expect(screen.getByText("Other")).toBeVisible();
});

it("distinguishes unavailable data from a valid empty scan", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({}, {status:500}))
    .mockResolvedValueOnce(Response.json({...report,scanned:0,groups:[]}));
  vi.stubGlobal("fetch",fetch);
  open();
  fireEvent.click(await screen.findByText("Retry"));
  await waitFor(() => expect(screen.getByText(/No eligible/)).toBeVisible());
});

it("only promotes reviewed production failures after confirmation", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json(report))
    .mockResolvedValueOnce(Response.json({id: "saved",status:"PROMOTED"}));
  vi.stubGlobal("fetch", fetch);
  vi.stubGlobal("confirm", vi.fn().mockReturnValueOnce(false).mockReturnValueOnce(true));
  open();
  fireEvent.click(await screen.findByText(/Tool failure during a refund/));
  const button=screen.getByText("Save trace 2 as regression");
  fireEvent.click(button);
  expect(fetch).toHaveBeenCalledTimes(1);
  fireEvent.click(button);
  expect(await screen.findByText("Trace 2 · PROMOTED case ↗")).toHaveAttribute("href","/cases/saved");
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({traceId:"b"});
});
