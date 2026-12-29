import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import Reliability from "./page";

afterEach(()=>{
  vi.unstubAllGlobals();
  window.history.replaceState(null,"","/");
});

const choose=(name:string)=>fireEvent.click(screen.getByRole("button",{name}));

it("keeps the fictional workspace isolated and updates comparison data when switching agents", async()=>{
  const fetch=vi.fn();
  vi.stubGlobal("fetch",fetch);
  render(await Reliability({searchParams:Promise.resolve({demo:"1"})}));
  expect(screen.getByText("96%")).toBeVisible();
  expect(screen.getByText("$0.01500")).not.toBeVisible();
  fireEvent.click(screen.getByText(/Regression coverage, cost and estimated impact/));
  expect(screen.getByText("$0.01500")).toBeVisible();
  fireEvent.click(screen.getByText("Reliability Copilot"));
  choose("Suggest regression tests");
  choose("Review regression");
  choose("Simulate approval");
  expect(screen.getByText(/Regression simulated/)).toBeVisible();
  choose("Investigate");
  expect(screen.getByText("Refund error spike")).toBeVisible();
  expect(screen.getByRole("link",{name:/Minimize a failure/})).toHaveAttribute("href","/assurance/minimize?demo=1");
  choose("Test");
  expect(screen.getByRole("link",{name:/Scenario Studio/})).toHaveAttribute("href","/assurance?tab=world&studio=1&demo=1");
  expect(screen.getByRole("link",{name:/Scenario library/})).toHaveAttribute("href","/reliability/builder?library=1&demo=1");
  fireEvent.click(screen.getByText(/Advanced testing/));
  expect(screen.getByRole("link",{name:/Memory lab/})).toHaveAttribute("href","/audits/memory-lab?demo=1");
  expect(screen.getByRole("link",{name:/Concurrent agents/})).toHaveAttribute("href","/assurance/concurrency?demo=1");
  choose("Release");
  expect(screen.getByRole("link",{name:/Agent digital twin/})).toHaveAttribute("href","/reliability/twins?agent=support-bot&demo=1");
  expect(screen.getByText("3.6%")).toBeVisible();
  fireEvent.click(screen.getByRole("button",{name:/Release evidence/}));
  fireEvent.click(screen.getByText("Reliability science"));
  fireEvent.change(screen.getByLabelText("Demo comparison size"),{target:{value:"200"}});
  expect(screen.getByRole("row",{name:/Holdout/})).toHaveTextContent("Regressed");
  expect(screen.getByText("2 of 36 failed",{exact:false})).toBeVisible();
  fireEvent.click(screen.getByRole("combobox",{name:"Agent"}));
  fireEvent.click(screen.getByRole("option",{name:/travel-planner/}));
  expect(screen.getByText("travel-v9")).toBeVisible();
  expect(screen.queryByText("support-v42")).toBeNull();
  fireEvent.click(screen.getByRole("combobox",{name:"Agent"}));
  fireEvent.click(screen.getByRole("option",{name:/invoice-review/}));
  expect(screen.getByText(/5\/5 passed/)).toBeVisible();
  expect(screen.getByRole("link",{name:/Release Guardian/})).toHaveAttribute("href","/gates?guardian=1&demo=1");
  expect(window.location.search).toContain("agent=invoice-review&tab=release&demo=1");
  expect(fetch).not.toHaveBeenCalled();
});

it("scopes live trace and version links by ID and does not present missing staging data as zero",async()=>{
  const fetch=vi.fn().mockResolvedValue(Response.json({
    agent:"support desk",agent_id:"a&b",agents:[{slug:"support desk",open:0}],
    production:{traces:1,graded:0,failed:0},safety:{counted:0,flagged:0,score:null,reviewed:0},
    covered:0,events:[],checks:[],trend:[],status:"INSUFFICIENT_EVIDENCE",ref:"",
  }));
  vi.stubGlobal("fetch",fetch);
  render(await Reliability({searchParams:Promise.resolve({agent:"support desk",tab:"investigate"})}));
  expect(await screen.findByRole("link",{name:/Failed traces/})).toHaveAttribute("href","/traces?grade=FAIL&range=7d&agent=a%26b");
  choose("Release");
  expect(screen.getByRole("link",{name:/Compare versions/})).toHaveAttribute("href","/trends?view=compare&mode=versions&agent=a%26b");
  expect(screen.getAllByRole("cell").every(td=>td.textContent==="—")).toBe(true);
  expect(fetch).toHaveBeenCalledExactlyOnceWith("/api/assurance?agent=support+desk",expect.anything());
});

it("keeps the refund investigation connected and filters activity per agent",async()=>{
  const fetch=vi.fn();
  vi.stubGlobal("fetch",fetch);
  render(await Reliability({searchParams:Promise.resolve({demo:"1"})}));
  expect(screen.getByRole("link",{name:/Investigate INC-204/})).toHaveAttribute("href","/findings?tab=investigate&autopilot=1&demo=1");
  choose("Investigate");
  expect(screen.getByRole("link",{name:/Compare timelines/})).toHaveAttribute("href","/reliability/replay?demo=1");
  choose("Test");
  expect(screen.getByRole("link",{name:/Benchmark judges/})).toHaveAttribute("href","/calibration?view=benchmark&demo=1");
  choose("Activity");
  expect(window.location.search).toContain("tab=activity");
  expect(screen.getByText("Retry reproduced")).toBeVisible();
  fireEvent.change(screen.getByLabelText("Activity type"),{target:{value:"Scenario"}});
  expect(screen.queryByText("Retry reproduced")).toBeNull();
  expect(screen.getByText("Lost refund receipt")).toBeVisible();
  fireEvent.click(screen.getByRole("combobox",{name:"Agent"}));
  fireEvent.click(screen.getByRole("option",{name:/invoice-review/}));
  expect(screen.getByText("Invoice disputes")).toBeVisible();
  expect(screen.queryByText("Lost refund receipt")).toBeNull();
  expect(fetch).not.toHaveBeenCalled();
});

it("opens live activity without fictional evidence",async()=>{
  vi.stubGlobal("fetch",vi.fn().mockResolvedValue(Response.json({
    agent:"support-bot",agents:[{slug:"support-bot",open:0}],
    production:{traces:0,graded:0,failed:0},safety:{flagged:0},covered:0,events:[],
    activity:[{kind:"Release",at:"2026-12-27T11:02:00Z",title:"Gate finished",detail:"r2",href:"/gates/g1"}],
    checks:[],trend:[],status:"INSUFFICIENT_EVIDENCE",ref:"",
  })));
  render(await Reliability({searchParams:Promise.resolve({agent:"support-bot",tab:"activity"})}));
  expect(await screen.findByRole("link",{name:/Gate finished/})).toHaveAttribute("href","/gates/g1");
  expect(screen.getByText(/11:02/)).toBeVisible();
  expect(screen.getAllByRole("link").some(a=>a.getAttribute("href")?.includes("INC-204"))).toBe(false);
  expect(screen.queryByText("Review the candidate")).toBeNull();
});
