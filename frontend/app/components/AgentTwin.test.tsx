import {fireEvent, render, screen} from "@testing-library/react";
import {afterEach,expect,it,vi} from "vitest";
import {AgentTwin} from "./AgentTwin";
import {demoCalibration,failureInterval,meanCost} from "./twinCalibration";
import {campaign,demoProfile,presets} from "./twinCampaign";

afterEach(()=>vi.unstubAllGlobals());

it("replays 500 matched requests and separates escalations from failures",()=>{
  const [a,b,c]=presets.map(v=>campaign(demoProfile,v,false));
  expect(a.rows).toHaveLength(500);
  expect(b.rows.map(r=>r.kind)).toEqual(c.rows.map(r=>r.kind));
  expect(a.success).toBeLessThan(400);
  expect(b.success).toBe(500);
  expect(c.escalated).toBe(330);
  expect(c.success).toBe(170);
  expect(campaign(demoProfile,presets[0],true).success).toBeLessThan(a.success);
});

it("compares outcomes and clones baseline locally",()=>{
  const request=vi.fn();
  vi.stubGlobal("fetch",request);
  render(<AgentTwin demo agent="refund"/>);
  expect(screen.getByText("Baseline · Duplicate")).toBeVisible();
  expect(screen.getByText("Candidate A · Completed")).toBeVisible();
  fireEvent.click(screen.getByText("Clone baseline"));
  expect(screen.getByText("Candidate A · Duplicate")).toBeVisible();
  fireEvent.click(screen.getByText("Reset configuration"));
  expect(screen.getByText("Candidate A · Completed")).toBeVisible();
  expect(request).not.toHaveBeenCalled();
});

it("saves only settings and a revision with explicit consent",async()=>{
  const request=vi.fn().mockResolvedValueOnce(Response.json(null)).mockResolvedValueOnce(Response.json({
    agent:"test",revision:1,variants:presets,stress:false,profile:demoProfile,captured:"2026-12-01T00:00:00Z"
  })).mockResolvedValueOnce(Response.json({detail:"Twin changed"},{status:409}));
  vi.stubGlobal("fetch",request);
  render(<AgentTwin demo={false} agent="test"/>);
  fireEvent.click(await screen.findByText("Create twin"));
  expect(JSON.parse(request.mock.calls[1][1].body)).toEqual({agent:"test",revision:0,variants:presets,stress:false,refresh:true,load:"normal"});
  expect(await screen.findByText("Save settings")).toBeDisabled();
  fireEvent.click(screen.getByLabelText("Inject extra timeouts"));
  fireEvent.click(screen.getByText("Save settings"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Twin changed");
  expect(JSON.parse(request.mock.calls[2][1].body)).toMatchObject({revision:1,stress:true,refresh:false});
});

it("replays the measured p95 and spend, falling back independently on sparse data",()=>{
  const run=campaign(demoProfile,presets[0],false,demoCalibration);
  expect(run.p95).toBe(2410);
  expect(run.cost).toBeCloseTo(meanCost(demoCalibration)!*500,6);
  const sparse=campaign(demoProfile,presets[0],false,{...demoCalibration,cost:{n:12}});
  expect(sparse.p95).toBe(run.p95);
  expect(sparse.cost).toBe(campaign(demoProfile,presets[0],false).cost);
  expect(failureInterval({...demoCalibration,tools:0,failed:0})).toBeNull();
  const interval=failureInterval(demoCalibration)!;
  expect(interval[0]).toBeLessThan(40/1190);
  expect(interval[1]).toBeGreaterThan(40/1190);
});

it("compares deployments and applies matched stress without touching the workspace",()=>{
  const request=vi.fn();
  vi.stubGlobal("fetch",request);
  render(<AgentTwin demo agent="refund"/>);
  fireEvent.click(screen.getByText(/Check forecast accuracy/));
  expect(screen.getByText("+150 ms")).toBeVisible();
  fireEvent.change(screen.getByRole("combobox",{name:"Traffic"}),{target:{value:"outage"}});
  expect(screen.getByText("Candidate A · Unavailable")).toBeVisible();
  expect(screen.getByText("100 failed · 0 escalated")).toBeVisible();
  fireEvent.change(screen.getByRole("combobox",{name:"Traffic"}),{target:{value:"spike"}});
  expect(screen.getByText("Baseline · Overloaded")).toBeVisible();
  expect(screen.getByText("50 failed · 0 escalated")).toBeVisible();
  expect(request).not.toHaveBeenCalled();
});
