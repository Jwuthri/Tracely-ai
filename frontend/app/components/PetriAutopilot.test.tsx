import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PetriAutopilot } from "./PetriAutopilot";
import { incidentDemo } from "@/app/lib/incidentDemo";

afterEach(()=>vi.unstubAllGlobals());

it("links the shared incident and keeps simulated approval and recurrence local",()=>{
  const fetch=vi.fn();
  vi.stubGlobal("fetch",fetch);
  render(<PetriAutopilot demo/>);
  expect(screen.getByRole("link",{name:/Investigate INC-204/})).toHaveAttribute("href",incidentDemo.investigate);
  expect(screen.getByRole("link",{name:/Try the fix/})).toHaveAttribute("href",incidentDemo.release);
  expect(screen.getByText(/3 new of 12/)).toBeVisible();
  fireEvent.click(screen.getByText("Review regression"));
  expect(screen.getByText(/ORD-204/)).toBeVisible();
  fireEvent.click(screen.getByText("Simulate approval"));
  expect(screen.getByRole("status")).toHaveTextContent("Disabled");
  fireEvent.click(screen.getByText("Simulate next scan"));
  expect(screen.getByText(/1 new of 13/)).toBeVisible();
  fireEvent.change(screen.getByLabelText("Scan history"),{target:{value:"2"}});
  expect(screen.getByText(/9 new of 9/)).toBeVisible();
  expect(screen.queryByText("Review regression")).toBeNull();
  fireEvent.click(screen.getByText("Schedule and limits"));
  fireEvent.click(screen.getByText("Pause monitoring"));
  expect(screen.getByText("Monitoring paused")).toBeVisible();
  expect(fetch).not.toHaveBeenCalled();
});

const empty={revision:"x",enabled:false,history:[],budget:2,admin:false};
it("shows a read-only view to members",async()=>{
  const fetch=vi.fn(async()=>Response.json(empty));
  vi.stubGlobal("fetch",fetch);
  render(<PetriAutopilot demo={false}/>);
  expect(await screen.findByText(/Only owners/)).toBeVisible();
  expect(screen.queryByText("Scan now")).toBeNull();
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("sends an explicit scan limit, requiring refresh after a conflict",async()=>{
  const fetch=vi.fn().mockResolvedValueOnce(Response.json({...empty,admin:true}))
    .mockResolvedValueOnce(new Response("",{status:409}));
  vi.stubGlobal("fetch",fetch);
  render(<PetriAutopilot demo={false}/>);
  fireEvent.click(await screen.findByText("Schedule and limits"));
  fireEvent.change(screen.getByLabelText(/Patterns per scan/),{target:{value:"5"}});
  fireEvent.click(screen.getByText("Scan now"));
  expect(await screen.findByRole("alert")).toBeVisible();
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({action:"scan",budget:5,confirm:true,revision:"x"});
});
