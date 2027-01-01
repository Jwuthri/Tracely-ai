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

it("evolves the shared incident and remembers a reviewed pattern without approving a draft",async()=>{
  const {demoSnapshot,recordDemoStep}=await import("@/app/lib/incidentDemo");
  recordDemoStep("reset");
  const fetch=vi.fn();
  vi.stubGlobal("fetch",fetch);
  render(<PetriAutopilot demo/>);
  expect(screen.getByText("New version match")).toBeVisible();
  fireEvent.click(screen.getByText(/Evolution · 4\/9/));
  expect(screen.getByText(/v2.4.0/)).toBeVisible();
  fireEvent.click(screen.getByText("Confirm reviewed weakness"));
  expect(screen.getByText("Review regression")).toBeVisible();
  fireEvent.click(screen.getByText("Simulate next scan"));
  expect(screen.getByText(/Evolution · 6\/9/)).toBeVisible();
  expect(screen.getByText("Team confirmed")).toBeVisible();
  expect(demoSnapshot()).toContain("explored");
  fireEvent.click(screen.getByText("Withdraw confirmation"));
  expect(screen.queryByText("Team confirmed")).toBeNull();
  expect(screen.getByRole("link",{name:/Verify a candidate/})).toHaveAttribute("href",incidentDemo.verify);
  expect(fetch).not.toHaveBeenCalled();
  recordDemoStep("reset");
});

const pattern={ref:"ref",agent:"billing",title:"Tool failure during a refund",fresh:2,count:2,after:3,before:1,total:3};
const scanned={...empty,admin:true,history:[{at:100,scanned:45,patterns:[pattern]}]};
const preview={
  cases:["Missing receipt","Rejected submission","Authorized request"].map(title=>({title,instruction:"Ask about a refund."})),
  audits:[{id:"a",name:"Refunds",model:"example",cap:2,fingerprint:"hash"}],
  versions:{v:"v2"},addition:"Check status.",report:null,
};
const report={
  pair:"pair",audit:"a",status:"Review fix",reason:"Review the result.",
  arms:[{id:"one",addition:"",usd:.1,valid:true,completed:true},{id:"two",addition:"Check status.",usd:.2,valid:true,completed:true}],
  outcomes:["Repaired","Clean","Clean"],recommendation:{title:"Missing receipt",goal:"Simulate lost receipt.",scenario:null},
};

it("previews for free, clears approval after edits and sends the reviewed change",async()=>{
  const fetch=vi.fn().mockResolvedValueOnce(Response.json(scanned)).mockResolvedValueOnce(Response.json(preview))
    .mockResolvedValueOnce(Response.json({report:{...report,status:"Running",recommendation:null,outcomes:[]}}));
  vi.stubGlobal("fetch",fetch);
  render(<PetriAutopilot demo={false}/>);
  fireEvent.click(await screen.findByText(/Compare prompts/));
  const run=await screen.findByText("Run comparison");
  expect(run).toBeDisabled();
  expect(fetch.mock.calls.map(c=>c[1].method)).toEqual([undefined,undefined]);
  const consent=screen.getByRole("checkbox");
  fireEvent.click(consent);
  expect(run).toBeEnabled();
  fireEvent.change(screen.getByLabelText("Add to the saved system prompt"),{target:{value:"Verify first."}});
  expect(run).toBeDisabled();
  fireEvent.click(consent);
  fireEvent.click(run);
  expect(await screen.findByText("Running")).toBeVisible();
  expect(screen.getByText(/View side by side/)).toHaveAttribute("href","/audits/compare?runs=one,two");
  expect(JSON.parse(fetch.mock.calls[2][1].body)).toEqual({
    ref:"ref",revision:"x",pair:"",action:"compare",approve:true,budget:1,addition:"Verify first.",audit:"a",fingerprint:"hash",
  });
  expect(screen.queryByText("Save disabled regression")).toBeNull();
});

it("keeps draft and deployed version approval separate and exposes single matches",async()=>{
  const latest={...scanned,history:[{at:900,patterns:[],scanned:5,watches:[{...pattern,version:"v",label:"v2",since:300,checked:900,lastMatch:800,sampled:5,matches:1}]}]};
  const fetch=vi.fn().mockResolvedValueOnce(Response.json(scanned)).mockResolvedValueOnce(Response.json({...preview,report}))
    .mockResolvedValueOnce(Response.json({scenario:"case"})).mockResolvedValueOnce(Response.json({revision:"next"}))
    .mockResolvedValueOnce(Response.json(latest));
  vi.stubGlobal("fetch",fetch);
  render(<PetriAutopilot demo={false}/>);
  fireEvent.click(await screen.findByText(/Compare prompts/));
  fireEvent.click(await screen.findByText("Save disabled regression"));
  expect(await screen.findByText(/Open recommended regression/)).toHaveAttribute("href","/scenarios?scenario=case");
  expect(screen.getByText("Watch version")).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Deployed version"),{target:{value:"v"}});
  fireEvent.click(screen.getByText("Watch version"));
  expect(await screen.findByText(/Signal returned/)).toBeVisible();
  expect(screen.getByText(/Manual scans only/)).toBeVisible();
  expect(JSON.parse(fetch.mock.calls[2][1].body)).toMatchObject({action:"draft",pair:"pair"});
  expect(JSON.parse(fetch.mock.calls[3][1].body)).toMatchObject({action:"watch",version:"v",pair:"pair"});
});
