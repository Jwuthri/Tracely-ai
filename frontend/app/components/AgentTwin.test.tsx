import {fireEvent, render, screen} from "@testing-library/react";
import {afterEach,expect,it,vi} from "vitest";
import {AgentTwin} from "./AgentTwin";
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
  expect(JSON.parse(request.mock.calls[1][1].body)).toEqual({agent:"test",revision:0,variants:presets,stress:false,refresh:true});
  expect(await screen.findByText("Save settings")).toBeDisabled();
  fireEvent.click(screen.getByLabelText("Inject extra timeouts"));
  fireEvent.click(screen.getByText("Save settings"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Twin changed");
  expect(JSON.parse(request.mock.calls[2][1].body)).toMatchObject({revision:1,stress:true,refresh:false});
});
