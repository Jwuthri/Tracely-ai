import {fireEvent,render,screen,waitFor,within} from "@testing-library/react";
import {afterEach,expect,it,vi} from "vitest";
import {StudyHistory} from "./StudyHistory";

afterEach(()=>vi.unstubAllGlobals());

it("compares release history, changes study and simulates schedules offline",()=>{
  const fetch=vi.fn();
  vi.stubGlobal("fetch",fetch);
  render(<StudyHistory agent="missing" demo/>);
  expect(screen.getByText("Regression · -24 pp")).toBeVisible();
  expect(screen.getByText("72%",{selector:"output"})).toBeVisible();
  const trend=within(screen.getByRole("group",{name:"Study trend"}));
  expect(trend.getAllByRole("button")).toHaveLength(30);
  fireEvent.click(trend.getByRole("button",{name:"Dec 19 · v42 · 96%"}));
  expect(screen.getByText("96%",{selector:"output"})).toBeVisible();
  fireEvent.click(screen.getByText("Consistency"));
  expect(screen.getByText("89%",{selector:"output"})).toBeVisible();
  fireEvent.click(screen.getByText("Simulate schedule"));
  expect(screen.getAllByText("Stop future runs")).toHaveLength(2);
  fireEvent.change(screen.getByLabelText("Agent"),{target:{value:"travel-planner"}});
  expect(screen.getByText("92%",{selector:"output"})).toBeVisible();
  expect(fetch).not.toHaveBeenCalled();
});

it("requires renewed approval after changing the budget and refreshes the exact agent",async()=>{
  const data={results:[],schedules:[],options:[{version:"sha",model:"x/y",measurement:"m"}]};
  const fetch=vi.fn().mockResolvedValueOnce(Response.json(data)).mockResolvedValueOnce(Response.json({id:"s"})).mockResolvedValueOnce(Response.json(data));
  vi.stubGlobal("fetch",fetch);
  render(<StudyHistory agent="a & b" demo={false}/>);
  const schedule=await screen.findByText("Schedule study");
  expect(schedule).toBeDisabled();
  const approval=screen.getByRole("checkbox");
  fireEvent.click(approval);
  expect(schedule).toBeEnabled();
  fireEvent.change(screen.getByLabelText("USD per run"),{target:{value:"0.5"}});
  expect(schedule).toBeDisabled();
  fireEvent.click(approval);
  fireEvent.click(schedule);
  expect(await screen.findByText("Schedule saved.")).toBeVisible();
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({approve:true,measurement:"m",runs:7,days:1,budget:0.5,kind:"chaos"});
  await waitFor(()=>expect(fetch.mock.calls[2]?.[0]).toBe("/api/study-history?agent=a%20%26%20b"));
});

it("does not compare incompatible SDK evidence or incomplete runs",async()=>{
  const base={source:"sdk",version:"v1",score:100,status:"complete",kind:"chaos",created:"2026-01-01",id:"a"};
  const results=[{...base,id:"b",version:"v2",created:"2026-01-03",settings:{rate:99}},
    {...base,id:"c",created:"2026-01-02",source:"worker"},{...base,settings:{rate:60}}];
  vi.stubGlobal("fetch",vi.fn().mockResolvedValueOnce(Response.json({results,schedules:[],options:[]})));
  render(<StudyHistory agent="demo" demo={false}/>);
  expect(await screen.findByText("100%",{selector:"output"})).toBeVisible();
  expect(screen.queryByText("Compare with")).toBeNull();
});
