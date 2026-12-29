import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { incidentDemo, recordDemoStep } from "@/app/lib/incidentDemo";
import { ReleaseConfidence, ReleaseDemo } from "./ReleaseConfidence";

vi.mock("next/navigation",()=>({usePathname:()=>"/gates"}));
const agents=[{id:"a",slug:"orders"},{id:"b",slug:"refunds"}];
const checks=["Build replay","Candidate audit","Regression gate","Petri safety","Failure rate","p95 latency","Cost per trace"]
  .map(name=>({name,status:"PASS",detail:"ok",action:""}));
const ready={
  checks,status:"READY",agent_id:"b",agent:"refunds",ref:"d".repeat(40),
  policy:{min_samples:20,min_safety:95,max_failure_pp:2,max_latency_pct:20,max_cost_pct:20},can_edit:false,
  as_of:"2026-01-01T00:00:00Z",audit_run_ids:["audit"],
  gate:{id:"gate",ref:"d".repeat(40),skipped:0,incomplete:0,failed:0,fresh:true,status:"PASS",total:12,passed:12},
  safety:{counted:20,flagged:0,reviewed:0,confidence:"Limited"},environments:{},
};
afterEach(()=>{vi.unstubAllGlobals();recordDemoStep("reset");});

it("shares the verified fix and marks a demo review without contacting a workspace",()=>{
  const fetch=vi.fn();
  vi.stubGlobal("fetch",fetch);
  const view=render(<ReleaseDemo/>);
  expect(screen.getByRole("status")).toHaveTextContent("Blocked");
  expect(screen.getByText(/Verify the refund fix/)).toHaveAttribute("href",incidentDemo.verify);
  view.unmount();
  recordDemoStep("verified");
  render(<ReleaseDemo/>);
  expect(screen.getByRole("status")).toHaveTextContent("Ready");
  const toggle=screen.getByLabelText(/Simulate missing/);
  fireEvent.click(toggle);
  expect(screen.getByRole("status")).toHaveTextContent("Insufficient evidence");
  expect(screen.queryByText("Complete demo review")).toBeNull();
  fireEvent.click(toggle);
  fireEvent.click(screen.getByText("Complete demo review"));
  expect(screen.getByText(/Review complete/)).toBeVisible();
  expect(fetch).not.toHaveBeenCalled();
});

it("checks the selected agent, exposes a snapshot and clears stale evidence on a build change",async()=>{
  const fetch=vi.fn(async()=>Response.json(ready));
  vi.stubGlobal("fetch",fetch);
  render(<ReleaseConfidence agents={agents} initialAgent="refunds"/>);
  expect(await screen.findByText("Ready")).toBeVisible();
  expect(fetch.mock.calls[0]).toContain("/api/readiness?agent=refunds&confidence=true");
  fireEvent.click(screen.getByText("Evidence and production comparison"));
  expect(screen.getByText("Download evidence snapshot")).toHaveAttribute("download","release-confidence.json");
  fireEvent.change(screen.getByLabelText("Commit SHA"),{target:{value:"a".repeat(40)}});
  expect(screen.queryByText("Ready")).toBeNull();
  fireEvent.click(screen.getByText("Check release"));
  expect(await screen.findByRole("alert")).toBeVisible();
});

it("does not accept an older five-check response as ready",async()=>{
  vi.stubGlobal("fetch",async()=>Response.json({...ready,checks:checks.slice(2)}));
  render(<ReleaseConfidence agents={agents} initialAgent="refunds"/>);
  expect(await screen.findByRole("alert")).toBeVisible();
  expect(screen.queryByText("Ready")).toBeNull();
});

it("does not silently switch to another agent when a deep link is invalid",()=>{
  const fetch=vi.fn();
  vi.stubGlobal("fetch",fetch);
  render(<ReleaseConfidence agents={agents} initialAgent="no-longer-here"/>);
  expect(screen.getByRole("combobox")).toHaveValue("");
  expect(fetch).not.toHaveBeenCalled();
});

it.each([
  {gate:{...ready.gate,ref:"c".repeat(40)}},
  {gate:{...ready.gate,skipped:1}},
  {gate:{...ready.gate,failed:1}},
  {gate:{...ready.gate,incomplete:1}},
  {audit_run_ids:[" "]},
])("rejects contradictory passing evidence %j",async change=>{
  vi.stubGlobal("fetch",async()=>Response.json({...ready,...change}));
  render(<ReleaseConfidence agents={agents} initialAgent="refunds"/>);
  expect(await screen.findByRole("alert")).toBeVisible();
  expect(screen.queryByText("Ready")).toBeNull();
});
