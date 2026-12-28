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

it("prioritizes issues, compares the two health inputs and keeps release decisions separate", () => {
  const fetch=vi.fn();
  vi.stubGlobal("fetch",fetch);
  render(<ReliabilityCenter demo workspace="overview"/>);
  expect(screen.getByText("91.25")).toBeVisible();
  expect(screen.getByText("Blocked")).toBeVisible();
  expect(screen.getByText("Refund error spike")).toBeVisible();
  expect(screen.queryByText("Add regression scenarios")).toBeNull();
  fireEvent.click(screen.getByRole("button",{name:"Show all 4 actions"}));
  expect(screen.getByText("Add regression scenarios")).toBeVisible();
  fireEvent.click(screen.getByText("Regression coverage, cost and estimated impact"));
  expect(screen.getByText("$576.00")).toBeVisible();
  fireEvent.click(screen.getByText("Reliability Copilot"));
  fireEvent.click(screen.getByRole("button",{name:"What changed?"}));
  expect(screen.getByText(/\+5 percentage points/)).toBeVisible();
  fireEvent.change(screen.getByLabelText("Agent"),{target:{value:"travel-planner"}});
  expect(screen.queryByText("91.25")).toBeNull();
  expect(screen.getByText(/More production grades needed/)).toBeVisible();
  fireEvent.change(screen.getByLabelText("Agent"),{target:{value:"invoice-review"}});
  expect(screen.getByText("98.33")).toBeVisible();
  expect(screen.getByText("Ready")).toBeVisible();
  fireEvent.click(screen.getByRole("button",{name:/Review release checks/}));
  expect(screen.getByText(/Release checks · 5/)).toBeVisible();
  fireEvent.click(screen.getByRole("button",{name:"Test"}));
  expect(screen.getByRole("link",{name:/Scenario library/})).toHaveAttribute("href","/reliability/builder?library=1&demo=1");
  expect(fetch).not.toHaveBeenCalled();
});

it.each([[50,40,50,false],[100,79,20,false],[100,80,20,true]])(
  "checks grade coverage for %i traces with %i graded and a minimum of %i",async(traces,graded,min_samples,enough)=>{
    const report={
      agents:[{slug:"example",open:0}], agent:"example",status:"BLOCKED",ref:"v9",
      policy:{min_samples},production:{traces,graded,failed:8},
      safety:{counted:100,flagged:0,confidence:"High",reviewed:0,score:100},
      covered:0,trend:[],events:[],
      checks:[{name:"Regression gate",status:"BLOCKED",action:"Fix the failing case.",detail:"1 failed"}],
    };
    vi.stubGlobal("fetch",vi.fn().mockResolvedValue({ok:true,json:async()=>report}));
    render(<ReliabilityCenter workspace="overview" demo={false}/>);
    expect(await screen.findByText("Blocked")).toBeVisible();
    if(enough) expect(screen.getByText("90")).toBeVisible();
    else expect(screen.getByText(/More production grades needed/)).toBeVisible();
  },
);
