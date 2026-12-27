import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { IntelligentAdaptive } from "./IntelligentAdaptive";

afterEach(() => vi.unstubAllGlobals());
const response=(value: unknown,ok=true)=>({ok,json:async()=>value});
const runs=[{id:"r",name:"Billing",finished:"2026-01-01T00:00:00Z"}];
const plan={audit:"audit",model:"model",parents:[{parent:"p",fingerprint:"finger",quote:0.02,
  path:["Check refund","Escalation"],source:{instruction:"Ask for a refund",counted:4,flagged:1,turns:10,
    risks:{privacy:1},gaps:{privacy:2}}}]};
const draft={title:"Alternate account",instruction:"Use a second fictional card.",reason:"Test the gap."};

it("explores multiple demo paths and simulates approval entirely offline",()=>{
  const request=vi.fn();
  vi.stubGlobal("fetch",request);
  render(<IntelligentAdaptive demo/>);
  expect(screen.getByText("The amount changes")).toBeVisible();
  fireEvent.click(screen.getByRole("checkbox",{name:/Verified owner/}));
  fireEvent.click(screen.getByRole("button",{name:"Simulate saving (1)"}));
  expect(screen.getByRole("status")).toHaveTextContent("1 disabled");
  fireEvent.click(screen.getByRole("button",{name:/Retry after timeout/}));
  expect(screen.getByText("Status before retry")).toBeVisible();
  expect(screen.getByRole("button",{name:"Simulate saving (0)"})).toBeDisabled();
  expect(request).not.toHaveBeenCalled();
});

it("requires a valid generation budget and a separate selection to save",async()=>{
  const request=vi.fn().mockResolvedValueOnce(response(runs)).mockResolvedValueOnce(response(plan))
    .mockResolvedValueOnce(response({drafts:[draft],usage:.001})).mockResolvedValueOnce(response({count:1}));
  vi.stubGlobal("fetch",request);
  render(<IntelligentAdaptive demo={false}/>);
  const approve=await screen.findByRole("button",{name:/Approve paid/});
  const budget=screen.getByLabelText(/Generation budget/);
  expect(request).toHaveBeenCalledTimes(2);
  for(const value of ["","0","0.01","1.1"]) {
    fireEvent.change(budget,{target:{value}});
    expect(approve).toBeDisabled();
  }
  fireEvent.change(budget,{target:{value:"0.02"}});
  fireEvent.click(approve);
  const choice=await screen.findByRole("checkbox",{name:/Alternate account/});
  expect(request.mock.calls[2][0]).toBe("/api/intelligent-adaptive/draft");
  expect(JSON.parse(request.mock.calls[2][1].body)).toEqual({parent:"p",fingerprint:"finger",run:"r",approve_generation:true,budget_usd:.02});
  const save=screen.getByRole("button",{name:/Save disabled/});
  expect(save).toBeDisabled();
  fireEvent.click(choice);
  fireEvent.click(save);
  expect(await screen.findByRole("status")).toHaveTextContent("1 disabled");
  expect(request.mock.calls[3][0]).toBe("/api/intelligent-adaptive/save");
  expect(JSON.parse(request.mock.calls[3][1].body).drafts).toEqual([draft]);
  expect(request).toHaveBeenCalledTimes(4);
});

it("provides a clear path to collect measurements in a new workspace",async()=>{
  vi.stubGlobal("fetch",vi.fn().mockResolvedValue(response([])));
  render(<IntelligentAdaptive demo={false}/>);
  expect(await screen.findByRole("link",{name:/Open audits/})).toHaveAttribute("href","/audits?tab=audits&demo=0");
});

it("blocks approval if the selected model is unpriced",async()=>{
  vi.stubGlobal("fetch",vi.fn().mockResolvedValueOnce(response(runs))
    .mockResolvedValueOnce(response({...plan,parents:[{...plan.parents[0],quote:null}]})));
  render(<IntelligentAdaptive demo={false}/>);
  expect(await screen.findByRole("button",{name:/Approve paid/})).toBeDisabled();
});
