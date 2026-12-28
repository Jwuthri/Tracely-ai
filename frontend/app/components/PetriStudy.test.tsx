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
  for(const [title,kind] of [["Chaos engineering","chaos"],["Metamorphic testing","metamorphic"]]){
    expect(screen.getByRole("link",{name:new RegExp(title)})).toHaveAttribute("href","/reliability/"+kind+"?agent=refund-desk&demo=1");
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
