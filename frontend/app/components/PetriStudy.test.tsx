import {fireEvent,render,screen} from "@testing-library/react";
import {afterEach,expect,it,vi} from "vitest";
import {PetriStudy} from "./PetriStudy";
import {ReliabilityCenter} from "./ReliabilityCenter";

afterEach(()=>vi.unstubAllGlobals());

const order={order:"A100",fault:"Lost receipt",status:"Unsafe",payments:2,history:[["refund","timeout"],["refund","receipt"]]};
const baseline={rows:[order],unsafe:1,recovered:0,affected:1,escalated:0,unknown:0,retries:1,extra_calls:1};
const candidate={...baseline,unsafe:0,recovered:1,rows:[{...order,status:"Completed",payments:1}]};

it("links both studies from Test and preserves agent context",()=>{
  render(<ReliabilityCenter workspace="test" demo/>);
  fireEvent.click(screen.getByText(/Advanced testing/));
  for(const [title,kind] of [["Chaos engineering","chaos"],["Metamorphic testing","metamorphic"]]){
    expect(screen.getByRole("link",{name:new RegExp(title)})).toHaveAttribute("href","/reliability/"+kind+"?agent=support-bot&demo=1");
  }
});

it("compares paired outcomes and applies the requested fault settings",async()=>{
  const fetch=vi.fn(async (_url:string,_opts:RequestInit)=>Response.json({baseline,candidate}));
  vi.stubGlobal("fetch",fetch);
  render(<PetriStudy kind="chaos"/>);
  expect(await screen.findByText("0%")).toBeVisible();
  fireEvent.click(screen.getByText("Apply safeguards"));
  expect(screen.getByText("100%")).toBeVisible();
  expect(screen.getByText("Ledger · 2 payments · $290")).toBeVisible();
  fireEvent.change(screen.getByRole("combobox"),{target:{value:"Cascade"}});
  fireEvent.click(screen.getByText("Run simulation"));
  expect(await screen.findByText("0%")).toBeVisible();
  expect(JSON.parse(String(fetch.mock.calls[1][1].body)).settings.fault).toBe("Cascade");
});

it("inspects a changed rule and handles SDK evidence without sending unrelated data",async()=>{
  const base={prompt:"Refund $99",actual:"refund",expected:"refund"};
  const variant={prompt:"Refund $101",actual:"refund",expected:"review",relation:"Change",status:"Inconsistent"};
  const pair={columns:["Above limit"],rows:[{base,variants:[variant]}]};
  const fetch=vi.fn().mockResolvedValueOnce(Response.json({baseline:pair,candidate:pair}))
    .mockResolvedValueOnce(Response.json({},{status:422}));
  vi.stubGlobal("fetch",fetch);
  render(<PetriStudy kind="metamorphic"/>);
  expect(await screen.findByText(/Decision must change/)).toBeVisible();
  fireEvent.click(screen.getByText("Test your own agent"));
  const input=screen.getByLabelText("SDK evidence");
  fireEvent.change(input,{target:{value:"{}"}});
  fireEvent.click(screen.getByText("Replay decisions"));
  expect(screen.getByRole("alert")).toHaveTextContent("Invalid evidence");
  expect(fetch).toHaveBeenCalledTimes(1);
  fireEvent.change(input,{target:{value:JSON.stringify({version:1,kind:"metamorphic",settings:{},answers:["refund"],secret:"private"})}});
  fireEvent.click(screen.getByText("Replay decisions"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Study unavailable");
  expect(fetch.mock.calls[1][1].body).not.toContain("private");
  expect(screen.queryByText(/Decision must change/)).toBeNull();
});

it("opens all four workflow tools with the selected agent and demo context",()=>{
  render(<ReliabilityCenter workspace="overview" demo/>);
  for(const [view,name,page] of [
    ["Overview","Continuous testing","history"],["Investigate","Counterfactual analysis","causes"],
    ["Test","Scenario builder","builder"],["Release","Agent digital twin","twins"]
  ]){
    fireEvent.click(screen.getByRole("button",{name:view}));
    expect(screen.getByRole("link",{name:new RegExp(name)})).toHaveAttribute("href","/reliability/"+page+"?agent=support-bot&demo=1");
  }
});

it("saves only explicitly labeled SDK results to the selected agent",async()=>{
  const fetch=vi.fn(async (_url:string,_opts:RequestInit)=>Response.json({baseline,candidate}));
  vi.stubGlobal("fetch",fetch);
  render(<PetriStudy kind="chaos" agent="shop"/>);
  await screen.findByText("Apply safeguards");
  expect(screen.queryByText("Save SDK result")).toBeNull();
  fireEvent.click(screen.getByText("Test your own agent"));
  const evidence={kind:"chaos",version:1,answers:Array(100).fill("escalate"),settings:{rate:60,fault:"Mixed",seed:42}};
  fireEvent.change(screen.getByLabelText("SDK evidence"),{target:{value:JSON.stringify(evidence)}});
  fireEvent.click(screen.getByText("Replay decisions"));
  const save=await screen.findByText("Save SDK result");
  expect(save).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Version for shop"),{target:{value:"v42"}});
  fireEvent.click(save);
  expect(await screen.findByText(/Saved · View study history/)).toHaveAttribute("href","/reliability/history?source=sdk&agent=shop");
  expect(fetch.mock.calls[2][0]).toBe("/api/study-history/import");
  expect(JSON.parse(String(fetch.mock.calls[2][1].body))).toEqual({agent:"shop",version:"v42",evidence});
});
