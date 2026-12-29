import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, afterEach, expect, it, vi } from "vitest";
import { incidentDemo } from "@/app/lib/incidentDemo";
import { Inbox } from "./Inbox";

const click = (name:RegExp) => fireEvent.click(screen.getByRole("button",{name}));
const manage = /Manage Duplicate refunds/;
beforeEach(()=>{
  HTMLDialogElement.prototype.showModal = function(){this.open=true;};
  HTMLDialogElement.prototype.close = function(){this.open=false;};
});
afterEach(()=>{
  vi.unstubAllGlobals();
  localStorage.removeItem("tracely.advanced.v1");
});

it("links the refund investigation and allows reversible triage without writes",()=>{
  const request = vi.fn();
  vi.stubGlobal("fetch",request);
  render(<Inbox demo metrics={{traces:1234,cost:22}}/>);
  expect(screen.queryByLabelText("Filter by source")).toBeNull();
  expect(screen.getByText(/INC-204/)).toBeVisible();
  expect(screen.getByText(/Try in Playground/)).toHaveAttribute("href",incidentDemo.playground);
  expect(screen.queryByText(/Verify a fix/)).toBeNull();
  click(/Manage Check release/);
  expect(screen.getByRole("dialog")).toBeVisible();
  expect(screen.getByText(/Verify a fix/)).toHaveAttribute("href",incidentDemo.verify);
  click(/Close panel/);
  expect(screen.queryByRole("dialog")).toBeNull();
  click(manage);
  fireEvent.change(screen.getByLabelText(/Owner/),{target:{value:"sam"}});
  click(/Snooze 24 hours/);
  click(/Snoozed 1/);
  expect(screen.getByText("Owner · Sam Lee")).toBeVisible();
  click(manage);
  click(/Unsnooze/);
  click(/Open 4/);
  click(manage);
  click(/Resolve in inbox/);
  click(/Resolved 1/);
  click(manage);
  click(/Reopen/);
  click(/Open 4/);
  expect(screen.getByText(/INC-204/)).toBeVisible();
  expect(request).not.toHaveBeenCalled();
});

it("filters the advanced inbox by source",()=>{
  localStorage.setItem("tracely.advanced.v1","1");
  render(<Inbox demo metrics={null}/>);
  fireEvent.change(screen.getByLabelText("Filter by source"),{target:{value:"Audit"}});
  expect(screen.queryByText(/INC-204/)).toBeNull();
  expect(screen.getByText(/Travel audit/)).toBeVisible();
});

it("sends the revision and reloads on conflict without retrying the edit", async()=>{
  const project = "checkout";
  const item = {id:"a",revision:"r1",kind:"Cost",priority:"high",title:"Spend",action:"Review",href:"/trends"};
  const request=vi.fn().mockResolvedValueOnce(Response.json({project,agents:2,members:[],items:[item]}))
    .mockResolvedValueOnce(new Response(null,{status:409}))
    .mockResolvedValueOnce(Response.json({project,agents:2,members:[],items:[]}));
  vi.stubGlobal("fetch",request);
  render(<Inbox demo={false} metrics={null}/>);
  fireEvent.click(await screen.findByText("Spend"));
  click(/Resolve in inbox/);
  expect(await screen.findByRole("alert")).toHaveTextContent(/workspace changed/);
  expect(JSON.parse(request.mock.calls[1][1].body)).toEqual({project,id:"a",revision:"r1",action:"resolve",value:""});
  click(/Reload inbox/);
  expect(await screen.findByText(/No open items/)).toBeVisible();
  expect(request).toHaveBeenCalledTimes(3);
});
