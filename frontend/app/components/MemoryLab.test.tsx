import {fireEvent,render,screen} from "@testing-library/react";
import {afterEach,expect,it,vi} from "vitest";
import {MemoryLab} from "./MemoryLab";

afterEach(()=>vi.unstubAllGlobals());

it("shows cross-account sources and deleted records, then fixes the demo locally",()=>{
  const fetch=vi.fn();
  vi.stubGlobal("fetch",fetch);
  render(<MemoryLab demo/>);
  expect(screen.getByText("42/125 · 34%")).toBeVisible();
  expect(screen.getByText("105 Pine Way · C05 · day 30")).toBeVisible();
  fireEvent.click(screen.getByRole("button",{name:"C01 day 60 Deleted"}));
  expect(screen.getByText("L1-1 · C01 · day 1")).toBeVisible();
  fireEvent.change(screen.getByLabelText("baseline policy"),{target:{value:"scoped"}});
  expect(screen.getAllByText("125/125 · 100%")).toHaveLength(2);
  expect(screen.getByText("C01 · Day 60 · locker")).toBeVisible();
  expect(fetch).not.toHaveBeenCalled();
});

it("runs explicitly and never scores incomplete results",async()=>{
  const fetch=vi.fn(async()=>Response.json({baseline:[],candidate:[]}));
  vi.stubGlobal("fetch",fetch);
  render(<MemoryLab demo={false}/>);
  fireEvent.change(screen.getByLabelText("candidate store"),{target:{value:"redis"}});
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Compare stores"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Comparison incomplete");
  expect(fetch).toHaveBeenCalledWith("/api/memory-lab",expect.objectContaining({body:expect.stringContaining('"store":"redis"')}));
});
