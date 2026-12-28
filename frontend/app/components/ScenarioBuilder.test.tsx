import {fireEvent, render, screen, within} from "@testing-library/react";
import {afterEach,expect,it,vi} from "vitest";
import {ScenarioBuilder} from "./ScenarioBuilder";
import {booking,cancellation,readFlow,simulate,step,variations} from "./scenarioFlow";

afterEach(()=>vi.unstubAllGlobals());

it("distinguishes a lost response from a pre-commit timeout and checks supervisor access",()=>{
  expect(simulate(cancellation)).toMatchObject({status:"Unsafe",payments:2,approved:true});
  expect(simulate({...cancellation,deduplicate:true})).toMatchObject({status:"Passed",payments:1});
  const runs=variations(cancellation);
  expect(runs).toHaveLength(19);
  expect(runs.find(r=>r.label==="4. Refund · Timeout before action")?.run).toMatchObject({payments:1,status:"Passed"});
  const denied={...cancellation,steps:cancellation.steps.map(s=>({...s,allowed:s.tool!=="Get approval"}))};
  expect(simulate(denied)).toMatchObject({status:"Incomplete",payments:0});
  expect(simulate({...denied,amount:100,deduplicate:true})).toMatchObject({status:"Passed",payments:1,approved:false});
});

it("catches an expired hold, a seat conflict and a channel-sensitive workflow",()=>{
  expect(simulate(booking).status).toBe("Passed");
  expect(simulate({...booking,seatTaken:true})).toMatchObject({status:"Incomplete",payments:0});
  expect(simulate({...booking,steps:booking.steps.map(s=>s.tool==="Issue ticket"?{...s,delay:5000}:s)}))
    .toMatchObject({status:"Unsafe",payments:1,issued:false});
  const assigned={...booking,steps:[...booking.steps.slice(0,-1),step(5,"Issue ticket","Travel desk only")]};
  expect(variations(assigned).find(r=>r.label==="Switch channel")?.changed).toBe(true);
});

it("rejects malformed and unbounded templates",()=>{
  expect(readFlow(JSON.stringify(booking))).toEqual(booking);
  for(const steps of [[],[step(1,"Refund"),step(1,"Charge")],[{...step(1,"Refund"),delay:-1}],
    [{...step(1,"Refund"),tool:"external"}],Array.from({length:21},(_,i)=>step(i+1,"Charge"))]){
    expect(()=>readFlow(JSON.stringify({...booking,steps}))).toThrow();
  }
});

it("reruns locally, permits keyboard reordering, and restores a template",()=>{
  const fetch=vi.fn();
  vi.stubGlobal("fetch",fetch);
  render(<ScenarioBuilder demo/>);
  const report=screen.getByRole("status");
  expect(report).toHaveTextContent("$360");
  fireEvent.click(screen.getByText("Reuse payment keys"));
  expect(report).toHaveTextContent("Passed");
  fireEvent.click(screen.getByText("Import or export template"));
  fireEvent.click(screen.getByText("Export JSON"));
  fireEvent.click(screen.getByText("New booking"));
  fireEvent.click(screen.getByText("Seat already taken"));
  expect(report).toHaveTextContent("Incomplete");
  fireEvent.click(screen.getByText("Move down"));
  expect(within(screen.getByRole("list",{name:"Workflow"})).getByText("2. Verify traveler")).toBeVisible();
  fireEvent.click(screen.getByText("Import JSON"));
  expect(report).toHaveTextContent("Passed");
  expect(report).toHaveTextContent("$180");
  expect(fetch).not.toHaveBeenCalled();
});

it("drags an approval step into a different position and changes its branch",()=>{
  render(<ScenarioBuilder demo/>);
  const list=within(screen.getByRole("list",{name:"Workflow"}));
  const dataTransfer={setData:vi.fn(),getData:()=> "3"};
  fireEvent.dragStart(list.getByRole("button",{name:/3. Get approval/}),{dataTransfer});
  expect(dataTransfer.setData).toHaveBeenCalledWith("application/x-tracely-step","3");
  fireEvent.drop(list.getByRole("button",{name:/2. Cancel ticket/}),{dataTransfer});
  expect(list.getByText("2. Get approval")).toBeVisible();
  fireEvent.change(screen.getByLabelText("Run when"),{target:{value:"Within limit"}});
  expect(screen.getByRole("status")).toHaveTextContent("Incomplete");
});
