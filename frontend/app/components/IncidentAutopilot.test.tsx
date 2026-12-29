import { fireEvent,render,screen } from "@testing-library/react";
import { afterEach,expect,it,vi } from "vitest";
import { incidentDemo } from "@/app/lib/incidentDemo";
import { IncidentInvestigator } from "./IncidentInvestigator";
import { investigate,IncidentAutopilot } from "./IncidentAutopilot";
import { readFlow,simulate } from "./scenarioFlow";

afterEach(()=>vi.unstubAllGlobals());

it.each(["refund","booking"] as const)("tests each %s alternative against controls and exports executable probes",workflow=>{
  const {results,suite,winner}=investigate(workflow,84);
  expect(results.map(r=>r.passed)).toEqual([3,1,4,5]);
  expect(winner?.policy).toBe("Reuse payment key");
  expect(new Set(suite.map(f=>JSON.stringify(f))).size).toBe(5);
  for(const f of suite){
    const flow=readFlow(JSON.stringify(f));
    const run=simulate(flow,({tool})=>tool==="Charge"||tool==="Refund"?"keyed":"execute");
    expect(run.status).toBe("Passed");
  }
});

it("connects the fictional incident to replay and changes policy without remote actions",()=>{
  const fetch=vi.fn();
  vi.stubGlobal("fetch",fetch);
  render(<IncidentInvestigator demo autopilot/>);
  expect(screen.getByText(/12 matching traces/)).toBeVisible();
  expect(screen.getByText(/Original receipt reused/)).toBeVisible();
  fireEvent.click(screen.getByText("Retry immediately"));
  expect(screen.getByText(/2 payments after receipt loss/)).toBeVisible();
  fireEvent.click(screen.getByText("Regression checks"));
  expect(screen.getAllByText("Unsafe · Payments 2")).toHaveLength(2);
  expect(screen.getByRole("link",{name:/Explore timelines/})).toHaveAttribute("href",incidentDemo.replay);
  fireEvent.click(screen.getByRole("button",{name:/Booking correction/}));
  expect(screen.getByText(/No automatic replay/)).toBeVisible();
  expect(screen.queryByText(/Suggested fix/)).toBeNull();
  expect(fetch).not.toHaveBeenCalled();
});

it("withholds suggestions without recurrence",()=>{
  render(<IncidentAutopilot demo={false} evidence={{samples:1,repeated:1,workflow:"refund"}}/>);
  expect(screen.queryByText(/Suggested fix/)).toBeNull();
});

it("prefers recurring patterns on the read-only workspace scan",async()=>{
  const item={title:"Tool failure during a refund",agent:"billing",traces:["a","b"],reasons:["Tool failure"],
    versions:[],audits:[],scenario:null,report:null};
  const groups=[{...item,ref:"none"},{...item,ref:"eligible",reconstruction:{samples:2,repeated:1,workflow:"refund"}}];
  const fetch=vi.fn().mockResolvedValue({ok:true,json:async()=>({groups,scanned:15})});
  vi.stubGlobal("fetch",fetch);
  render(<IncidentInvestigator demo={false} autopilot/>);
  expect(await screen.findByText(/2 matching traces/)).toBeVisible();
  expect(screen.queryByRole("link",{name:/Explore timelines/})).toBeNull();
  expect(screen.getByRole("link",{name:/Branch from trace/})).toHaveAttribute("href","/reliability/replay?trace=a");
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(fetch.mock.calls[0][1].method).toBe("GET");
});
