import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ReliabilityCenter } from "./ReliabilityCenter";

afterEach(() => vi.unstubAllGlobals());

it("changes agents, risk periods and impact without contacting the workspace", () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  render(<ReliabilityCenter demo/>);
  expect(screen.getByText("96%")).toBeVisible();
  expect(screen.getByText("91.25/100")).toBeVisible();
  expect(screen.getByText("$576.00")).toBeVisible();
  fireEvent.change(screen.getByLabelText("Cost per failure in USD"), {target:{value:"2.50"}});
  expect(screen.getByText("$120.00")).toBeVisible();
  fireEvent.click(screen.getByRole("button",{name:/Dec 22/}));
  expect(screen.getByText(/6 of 40 flagged/)).toBeVisible();
  expect(screen.getByRole("link",{name:/Replay the refund/})).toHaveAttribute("href","/assurance?tab=world&demo=1");
  fireEvent.change(screen.getByLabelText("Agent"),{target:{value:"travel-planner"}});
  expect(screen.getByText(/Production grades needed/)).toBeVisible();
  expect(screen.getByText("0 of 20 graded · 7d")).toBeVisible();
  expect(screen.getAllByText("Insufficient evidence")[0]).toBeVisible();
  fireEvent.change(screen.getByLabelText("Agent"),{target:{value:"invoice-review"}});
  expect(screen.getByText("Ready")).toBeVisible();
  expect(screen.getByText("4 of 4 findings linked")).toBeVisible();
  expect(fetch).not.toHaveBeenCalled();
});

it("handles unavailable and empty workspaces without inventing a score", async () => {
  const fetch = vi.fn().mockResolvedValueOnce({ok:false}).mockResolvedValueOnce({ok:true,json:async()=>({agents:[]})});
  vi.stubGlobal("fetch",fetch);
  render(<ReliabilityCenter demo={false}/>);
  fireEvent.click(await screen.findByText("Reload agents"));
  expect(await screen.findByText(/No registered agents/)).toBeVisible();
  expect(screen.queryByText("Ready")).toBeNull();
});

it("selects live agents using the workspace endpoint and rejects stale evidence", async () => {
  const report = {
    agents:[{slug:"first",open:2},{slug:"other & new",open:0}],
    agent:"first",ref:"v42",gate:{id:"g1"},status:"BLOCKED",
    production:{traces:100,graded:50,failed:5},
    safety:{counted:0,flagged:0,confidence:"Limited",reviewed:0,score:null},
    covered:0,trend:[],events:[],
    checks:[{name:"Regression gate",status:"BLOCKED",action:"Rerun gate.",detail:"3 failed"}],
  };
  const fetch=vi.fn().mockResolvedValue({ok:true,json:async()=>report});
  vi.stubGlobal("fetch",fetch);
  render(<ReliabilityCenter demo={false}/>);
  expect(await screen.findByText("90%")).toBeVisible();
  expect(screen.getByRole("link",{name:/Rerun gate/})).toHaveAttribute("href","/gates/g1");
  fireEvent.change(screen.getByLabelText("Agent"),{target:{value:"other & new"}});
  expect(await screen.findByRole("alert")).toBeVisible();
  expect(fetch.mock.calls[1][0]).toBe("/api/assurance?agent=other+%26+new");
  expect(screen.queryByText("90%")).toBeNull();
});
