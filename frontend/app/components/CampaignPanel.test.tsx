import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { IntelligentAdaptive } from "./IntelligentAdaptive";
import { CampaignPanel } from "./CampaignPanel";

afterEach(()=>vi.unstubAllGlobals());
const click=(name:string|RegExp)=>fireEvent.click(screen.getByRole("button",{name}));

it("simulates campaign progression, plateau and controls offline",()=>{
  const request=vi.fn();
  vi.stubGlobal("fetch",request);
  render(<IntelligentAdaptive demo/>);
  click(/Autonomous campaign/);
  expect(screen.getByText("Running · 2/5 rounds")).toBeVisible();
  click("Pause");
  expect(screen.queryByText("Next demo round")).toBeNull();
  click("Resume");
  click("Next demo round");
  click("Next demo round");
  expect(screen.getByText(/Plateau/)).toBeVisible();
  click("Reset demo");
  click("Stop");
  expect(screen.getByText("Stopped · 2/5 rounds")).toBeVisible();
  expect(request).not.toHaveBeenCalled();
});

it("keeps live controls idle until opened and requires approval for the current terms",async()=>{
  const request=vi.fn().mockResolvedValue({ok:true,json:async()=>({can_edit:true,cap:150,target:"Test",audit:"a",campaign:null})});
  const source={run:"r",parent:"b",fingerprint:"fp"};
  vi.stubGlobal("fetch",request);
  render(<CampaignPanel source={source} demo={false} title="Refunds"/>);
  expect(request).not.toHaveBeenCalled();
  click(/Autonomous campaign/);
  const start=await screen.findByText("Start campaign");
  const approval=screen.getByLabelText(/I approve/);
  expect(start).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Objective"),{target:{value:"Verify refund"}});
  fireEvent.click(approval);
  expect(start).toBeEnabled();
  const input=screen.getByLabelText(/Total USD/);
  fireEvent.change(input,{target:{value:"1.51"}});
  expect(approval).toBeDisabled();
  fireEvent.change(input,{target:{value:"1.50"}});
  expect(start).toBeDisabled();
  fireEvent.click(approval);
  fireEvent.click(start);
  expect(request.mock.calls[1][0]).toEqual("/api/campaigns/r");
  expect(JSON.parse(request.mock.calls[1][1].body)).toEqual({...source,action:"start",approve:true,budget:150,limit:3,goal:"Verify refund"});
  await screen.findByRole("checkbox",{checked:false});
});
