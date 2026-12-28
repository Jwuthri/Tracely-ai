import {fireEvent,render,screen,waitFor} from "@testing-library/react";
import {afterEach,expect,it,vi} from "vitest";
import {ScenarioBuilder} from "./ScenarioBuilder";
import {collections,draftFor,examples} from "./libraryStarters";
import {booking,readFlow,simulate} from "./scenarioFlow";

afterEach(()=>vi.unstubAllGlobals());

it("ships five distinct, valid templates per collection and covers all three outcomes",()=>{
  const sectors=Object.values(collections);
  expect(sectors).toHaveLength(6);
  for(const sector of sectors) expect(Object.keys(sector)).toHaveLength(5);
  const flows=sectors.flatMap(s=>Object.values(s));
  const unique=new Set(flows.map(flow=>JSON.stringify(flow)));
  expect(unique.size).toBe(30);
  expect(new Set([...unique].map(json=>simulate(readFlow(json)).status)))
    .toEqual(new Set(["Passed","Incomplete","Unsafe"]));
});

it("selects a fictional incident draft without copying the original text",()=>{
  for(const incident of examples){
    const draft=draftFor({...incident,summary:incident.summary+" customer@private.test"});
    expect(draft).not.toBeNull();
    expect(JSON.stringify(draft)).not.toContain("private");
    expect(simulate(draft!.flow).status).not.toBe("Passed");
  }
  expect(draftFor({name:"Other",summary:"Unrelated signal",trigger:"trace_failed",id:"x"})).toBeNull();
});

const click=(name:string|RegExp)=>fireEvent.click(screen.getByRole("button",{name}));
const panel=()=>click(/Scenario library/);

it("edits an incident, saves a revision, forks and exports a selection without network access",()=>{
  const request=vi.fn();
  vi.stubGlobal("fetch",request);
  const create=vi.fn(()=> "blob:example");
  vi.stubGlobal("URL",{createObjectURL:create,revokeObjectURL:vi.fn()});
  const download=vi.spyOn(HTMLAnchorElement.prototype,"click").mockImplementation(()=>{});
  try{
    render(<ScenarioBuilder demo library/>);
    click("Incidents");
    fireEvent.click(screen.getAllByText("Open draft")[0]);
    fireEvent.click(screen.getByText("Reuse payment keys"));
    expect(screen.getByRole("status")).toHaveTextContent("Passed");
    panel();click("Save scenario");
    expect(screen.getByText("Saved v1 in this demo until reload.")).toBeVisible();
    click("Save new version");
    expect(screen.getByText("Lost refund receipt · v2")).toBeVisible();
    click("Save a copy");
    expect(screen.getByText("Lost refund receipt · copy · v1")).toBeVisible();
    fireEvent.click(screen.getByLabelText("Include Lost refund receipt v2 in suite"));
    click("Download suite (1)");
    expect(create).toHaveBeenCalledWith(expect.any(Blob));
    expect(download).toHaveBeenCalledOnce();
    expect(request).not.toHaveBeenCalled();
  }finally{download.mockRestore();}
});

it("opens a sector example and recalculates the ledger",()=>{
  render(<ScenarioBuilder demo library/>);
  fireEvent.change(screen.getByLabelText("Collection"),{target:{value:"SaaS"}});
  click(/Activation timeout/);
  expect(screen.getByRole("status")).toHaveTextContent("$39");
  expect(screen.getByRole("status")).toHaveTextContent("Unsafe");
});

it("keeps the workspace and base on save and preserves unsaved edits on conflict",async()=>{
  const version={id:"pinned",series:"example",title:"Example",revision:5,flow:booking};
  const page={project:"workspace",versions:[],incidents:[],pinned:version,more:false};
  const fetch=vi.fn().mockResolvedValue({ok:true,json:async()=>page});
  vi.stubGlobal("fetch",fetch);
  render(<ScenarioBuilder pin="pinned" demo={false}/>);
  await screen.findByText("Shared version");
  expect(fetch).toHaveBeenCalledWith("/api/scenario-library?page=0&pin=pinned",{cache:"no-store"});
  click("Open");
  fireEvent.change(screen.getByLabelText("Fare (USD)"),{target:{value:"80"}});
  panel();
  await waitFor(()=>expect(screen.getByText("Save new version")).toBeEnabled());
  fetch.mockResolvedValueOnce({ok:false,json:async()=>({detail:"Conflict"})});
  click("Save new version");
  await screen.findByText("Conflict",{exact:false});
  const body=JSON.parse(fetch.mock.calls.at(-1)![1].body);
  expect(body).toEqual({project:"workspace",base:"pinned",title:"Example",flow:{...booking,amount:80}});
  expect(screen.getByRole("status")).toHaveTextContent("$80");
});
