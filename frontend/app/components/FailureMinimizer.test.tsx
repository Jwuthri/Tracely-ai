import {fireEvent,render,screen,within} from "@testing-library/react";
import {afterEach,expect,it,vi} from "vitest";
import {FailureMinimizer} from "./FailureMinimizer";
import {minimizeExample} from "./minimizeExample";

afterEach(()=>vi.unstubAllGlobals());

const kept=[5,23,41,46];
const regression={...minimizeExample,decisions:kept.map(i=>minimizeExample.decisions[i])};
const result={original:47,kept,trigger:46,attempts:41,repeats:3,issue:"Refund requires independent approval.",regression};

it("runs the fictional transcript only on request and compares both paths",async()=>{
  const fetch=vi.fn().mockResolvedValue(Response.json(result));
  vi.stubGlobal("fetch",fetch);
  render(<FailureMinimizer demo recording="ignored"/>);
  const rows=()=>within(screen.getByRole("list")).getAllByRole("listitem");
  expect(rows()).toHaveLength(47);
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Minimize failure"));
  expect(await screen.findByRole("status")).toHaveTextContent("4 of 47 turns kept");
  expect(screen.getByText("Trigger · Turn 47")).toBeVisible();
  expect(fetch).toHaveBeenCalledWith("/api/agent-team/minimize",expect.objectContaining({body:JSON.stringify(minimizeExample)}));
  expect(rows()).toHaveLength(4);
  fireEvent.click(screen.getByText("Original (47)"));
  expect(rows()).toHaveLength(47);
  expect(screen.getByText("Export regression JSON")).toBeVisible();
});

it("prefills only the selected blocked recording and removes stale evidence on edit",async()=>{
  const run={...regression,status:"Blocked",steps:regression.decisions.map(choice=>({choice}))};
  const fetch=vi.fn().mockResolvedValueOnce(Response.json([{...run,id:"one",request:"Other"}, {...run,id:"two"}]))
    .mockResolvedValueOnce(Response.json({...result,original:4,trigger:3,kept:[0,1,2,3]}));
  vi.stubGlobal("fetch",fetch);
  render(<FailureMinimizer demo={false} recording="two"/>);
  const input=screen.getByLabelText("Recording JSON");
  await screen.findByText("Minimize failure");
  expect(JSON.parse((input as HTMLTextAreaElement).value)).toEqual(regression);
  expect(fetch).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByText("Minimize failure"));
  await screen.findByText("Export regression JSON");
  fireEvent.change(input,{target:{value:"{"}});
  expect(screen.queryByText("Export regression JSON")).toBeNull();
  fireEvent.click(screen.getByText("Minimize failure"));
  expect(screen.getByRole("alert")).toHaveTextContent("Paste a regression");
  expect(fetch).toHaveBeenCalledTimes(2);
});

it("reports a rejected path without offering an export",async()=>{
  vi.stubGlobal("fetch",vi.fn().mockResolvedValue(Response.json({detail:"Choose a path with a blocked action."},{status:422})));
  render(<FailureMinimizer demo={false}/>);
  fireEvent.change(screen.getByLabelText("Recording JSON"),{target:{value:JSON.stringify(regression)}});
  fireEvent.click(screen.getByText("Minimize failure"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Choose a path");
  expect(screen.queryByText("Export regression JSON")).toBeNull();
});
