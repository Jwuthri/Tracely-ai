import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { IncidentInvestigator } from "./IncidentInvestigator";

afterEach(()=>vi.unstubAllGlobals());

it("simulates both decisions and a disabled regression without touching the workspace",()=>{
  const fetch=vi.fn();
  vi.stubGlobal("fetch",fetch);
  render(<IncidentInvestigator demo/>);
  expect(screen.getByText(/support-v42/)).toBeVisible();
  fireEvent.click(screen.getByText("AI second opinion"));
  fireEvent.click(screen.getByText("Simulate diagnosis"));
  expect(screen.getByText(/Verify · Compare the actions/)).toBeVisible();
  fireEvent.click(screen.getByText("Simulate comparison"));
  expect(screen.getByText("Review fix")).toBeVisible();
  expect(screen.getByText("Save disabled regression")).toBeDisabled();
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.click(screen.getByText("Save disabled regression"));
  expect(screen.getByRole("status")).toHaveTextContent("Simulated regression saved");
  fireEvent.click(screen.getByRole("button",{name:/Booking correction/}));
  fireEvent.click(screen.getByText("Simulate comparison"));
  expect(screen.getByText("Hold")).toBeVisible();
  fireEvent.click(screen.getByText("Reset demo"));
  expect(screen.queryByText("Hold")).toBeNull();
  expect(screen.queryByRole("status")).toBeNull();
  expect(fetch).not.toHaveBeenCalled();
});

const item={ref:"pattern",title:"Refund",agent:"Assistant",traces:["A104"],reasons:["Tool failure"],
  cause:"Unconfirmed state",instruction:"Retry",control:"Authorize",fix:"Verify",expect:"No duplicates",
  versions:[],audits:[{id:"a",name:"Travel",model:"model",cap:2,fingerprint:"f"}],scenario:null,report:null};
const inbox={scanned:1,groups:[item]};
const response=(data:unknown,ok=true)=>({ok,json:async()=>data});

it("binds paid approval to the reviewed budget and blocks repeat launches while running",async()=>{
  const fetch=vi.fn().mockResolvedValueOnce(response(inbox))
    .mockResolvedValueOnce(response({report:{status:"Running",audit:"a",arms:[{id:"one",status:"RUNNING",valid:false,usd:0}]}}));
  vi.stubGlobal("fetch",fetch);
  render(<IncidentInvestigator demo={false}/>);
  const start=await screen.findByText("Run paid comparison");
  expect(start).toBeDisabled();
  const approve=screen.getByRole("checkbox",{name:/paid comparison/});
  fireEvent.click(approve);
  expect(start).toBeEnabled();
  fireEvent.change(screen.getByRole("spinbutton"),{target:{value:"2"}});
  expect(start).toBeDisabled();
  fireEvent.click(approve);
  fireEvent.click(start);
  expect(await screen.findByText("Running")).toBeVisible();
  expect(screen.queryByText("Run paid comparison")).toBeNull();
  expect(screen.getByText(/Inspect run/)).toHaveAttribute("href","/audits/a/runs/one");
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({approve:true,ref:"pattern",action:"compare",budget:2,audit:"a",fingerprint:"f"});
});

it("supports a separate disabled scenario approval even without an eligible audit",async()=>{
  const fetch=vi.fn().mockResolvedValueOnce(response({scanned:1,groups:[{...item,audits:[]}]}))
    .mockResolvedValueOnce(response({detail:"Refresh incidents."},false)).mockResolvedValueOnce(response({scenario:"sc"}));
  vi.stubGlobal("fetch",fetch);
  render(<IncidentInvestigator demo={false}/>);
  const save=await screen.findByText("Save disabled regression");
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.click(save);
  expect(await screen.findByRole("alert")).toHaveTextContent("Refresh incidents.");
  expect(save).toBeDisabled();
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.click(save);
  expect(await screen.findByText(/Open saved regression/)).toHaveAttribute("href","/scenarios?scenario=sc");
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ref:"pattern",approve:true,action:"regression"});
});
