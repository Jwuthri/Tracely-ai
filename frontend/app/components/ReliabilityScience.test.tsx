import {fireEvent,render,screen,waitFor,within} from "@testing-library/react";
import {afterEach,expect,it,vi} from "vitest";
import {ReleaseScience} from "./ReleaseComparison";
import {ReliabilityScience,exampleScience} from "./ReliabilityScience";

afterEach(()=>{
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const expand=()=>fireEvent.click(screen.getByRole("button",{name:/Release evidence/}));
const details=()=>fireEvent.click(screen.getByText("Reliability science"));
const json=(value:unknown)=>({ok:true,json:async()=>value});
const left={id:"one",audit:"support",agent:"desk",ref:"v1",version:"version-id-1",finished:"2026-10-01",total:20};
const right={...left,id:"two",ref:"v2",version:"version-id-2",started:"2026-10-02",finished:"2026-10-02"};

it("shows an aggregate improvement concealing a holdout regression and reverses the direction offline",()=>{
  const request=vi.fn();
  vi.stubGlobal("fetch",request);
  render(<ReleaseScience demo agent="desk" version="v2"/>);
  expand();details();
  fireEvent.change(screen.getByLabelText("Demo comparison size"),{target:{value:"200"}});
  expect(within(screen.getByLabelText("Paired statistical result")).getByText("Improved")).toBeVisible();
  const holdout=screen.getByRole("row",{name:/Holdout/});
  expect(holdout).toHaveTextContent("Regressed");
  expect(holdout).toHaveTextContent("20/80");
  expect(screen.getByText(/Plan \d+ fresh groups/)).toBeVisible();
  fireEvent.click(screen.getByRole("button",{name:"Swap releases"}));
  expect(holdout).toHaveTextContent("Improved");
  expect(request).not.toHaveBeenCalled();
});

it("only pairs an earlier version of the selected agent and refuses a mismatched response",async()=>{
  const request=vi.fn().mockResolvedValueOnce(json([
    left,right,{...left,id:"d",agent:"other"},{...left,id:"f",finished:"2026-11-04"},
  ])).mockResolvedValueOnce(json({baseline:left,candidate:{...right,agent:"other"}}));
  vi.stubGlobal("fetch",request);
  render(<ReleaseScience demo={false} agent="desk" version="v2"/>);
  expect(request).not.toHaveBeenCalled();
  expand();
  const baseline=await screen.findByLabelText("Baseline");
  expect(within(baseline).getAllByRole("option")).toHaveLength(2);
  fireEvent.change(baseline,{target:{value:"one"}});
  fireEvent.change(screen.getByLabelText("Candidate"),{target:{value:"two"}});
  expect(await screen.findByRole("alert")).toHaveTextContent(/don’t match/);
});

it("indicates new instability and requires opt-in before fetching private prompts",async()=>{
  const request=vi.fn().mockResolvedValue(json({id:"wrong"}));
  vi.stubGlobal("fetch",request);
  const create=vi.fn(()=>"blob:example");
  vi.stubGlobal("URL",{createObjectURL:create,revokeObjectURL:vi.fn()});
  const clicked=vi.spyOn(HTMLAnchorElement.prototype,"click").mockImplementation(()=>{});
  const science={...exampleScience(20,false),manifests:[left,right].map(s=>({run:s.id,audit:s.audit,model:"m",version:s.version}))};
  render(<ReliabilityScience science={science} evidence={{higher:1,lower:4,tied:15,repeated:1,
    unstable:[{trial:4,total:2,baseline:0,candidate:1,left:"a",right:"b"}]}}/>);
  details();
  expect(screen.getByText(/Newly flaky at trial 4/)).toBeVisible();
  fireEvent.click(screen.getByRole("button",{name:/Download comparison/}));
  await waitFor(()=>expect(clicked).toHaveBeenCalledOnce());
  expect(request).not.toHaveBeenCalled();
  fireEvent.click(screen.getByLabelText(/Include private/));
  fireEvent.click(screen.getByRole("button",{name:/Download comparison/}));
  expect(await screen.findByRole("alert")).toBeVisible();
  expect(request).toHaveBeenCalledTimes(2);
  expect(clicked).toHaveBeenCalledOnce();
});
