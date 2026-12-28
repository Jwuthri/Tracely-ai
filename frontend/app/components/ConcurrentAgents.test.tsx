import {fireEvent, render, screen} from "@testing-library/react";
import {afterEach, expect, it, vi} from "vitest";
import {ConcurrentAgents} from "./ConcurrentAgents";
import {simulateRace, stressStudy, type Settings} from "./concurrencyStudy";

afterEach(()=>vi.unstubAllGlobals());

const settings:Settings={resource:"refund",agents:5,delay:120,interval:10,guarded:false};

it("uses identical timings when rerunning with atomic request keys",()=>{
  const plain=stressStudy(settings);
  const guarded=stressStudy({...settings,guarded:true});
  expect(plain.failed).toBe(100);
  expect(guarded.failed).toBe(0);
  for(const [i,r] of guarded.runs.entries()){
    expect(r.rows.map(t=>t.finish)).toEqual(plain.runs[i].rows.map(t=>t.finish));
    expect(r.rows.filter(t=>t.outcome==="Reused")).toHaveLength(4);
    expect(r.ledger).toEqual(plain.runs[i].ledger.slice(0,1));
  }
});

it("orders simultaneous reads before writes and breaks ties by agent",()=>{
  const run=simulateRace({...settings,interval:1,delay:1,agents:3},11);
  expect(run.rows.map(r=>r.read)).toEqual([0,0,1]);
  expect(run.ledger).toEqual([1,2]);
  expect(run.rows[2].outcome).toBe("Skipped");
  expect(simulateRace({...settings,interval:0,delay:1},11).ledger).toEqual([1,2,3,4,5]);
});

it("shows duplicate refunds and the fix offline, preserving the selected schedule",()=>{
  const fetch=vi.fn();
  vi.stubGlobal("fetch",fetch);
  render(<ConcurrentAgents demo/>);
  const report=screen.getByRole("status");
  expect(report).toHaveTextContent("Excess paid$580");
  const schedule=screen.getByLabelText("Schedule");
  fireEvent.change(schedule,{target:{value:"17"}});
  fireEvent.click(screen.getByRole("button",{name:/Agent 3 /}));
  expect(screen.getByText(/Agent 3 · Refund/)).toBeVisible();
  fireEvent.click(screen.getByText("Apply idempotency & rerun"));
  expect(schedule).toHaveValue("17");
  expect(report).toHaveTextContent("Excess paid$0");
  expect(report).toHaveTextContent("100 → 0");
  fireEvent.click(screen.getByText("Reset demo"));
  expect(report).toHaveTextContent("Excess paid$580");
  expect(fetch).not.toHaveBeenCalled();
});

it("rejects competing bookings and allows a serialized schedule to succeed unguarded",()=>{
  render(<ConcurrentAgents demo={false}/>);
  fireEvent.change(screen.getByLabelText("Shared record"),{target:{value:"seat"}});
  fireEvent.change(screen.getByLabelText("Start interval"),{target:{value:"0"}});
  const report=screen.getByRole("status");
  expect(report).toHaveTextContent("Guests confirmed3");
  fireEvent.click(screen.getByText("Apply version check & rerun"));
  expect(screen.getAllByText("Rejected")).toHaveLength(2);
  expect(report).toHaveTextContent("Guests confirmed1");
  fireEvent.click(screen.getByText("Remove version check"));
  fireEvent.change(screen.getByLabelText("Start interval"),{target:{value:"300"}});
  expect(report).toHaveTextContent("Failing schedules0 / 100");
  expect(screen.getAllByText("Skipped")).toHaveLength(2);
});
