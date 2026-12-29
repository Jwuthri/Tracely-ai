import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { WorldSimulator } from "./WorldSimulator";
import { FlightRecorder } from "./FlightRecorder";

afterEach(()=>vi.unstubAllGlobals());

it("shows 24 decisions, diagnoses a handoff and replays the last two steps offline",()=>{
  const fetch = vi.fn();
  vi.stubGlobal("fetch",fetch);
  render(<WorldSimulator demo/>);
  fireEvent.click(screen.getByText("Recordings"));
  const paths = within(screen.getByRole("group",{name:"Execution paths"}));
  expect(paths.getAllByRole("button")).toHaveLength(24);
  expect(screen.getByText(/Incorrect handoff/)).toBeVisible();
  fireEvent.click(screen.getByText("Inspect model inputs"));
  expect(screen.getByText(/Confirm eligibility/)).toBeVisible();
  fireEvent.click(screen.getByText("Replay from step 7"));
  expect(screen.getByText("Replayed · Refunded")).toBeVisible();
  expect(screen.getByText(/Parent · Manager · handoff/)).toBeVisible();
  expect(paths.getByRole("button",{name:"Replay 1 step 7 Manager approve"})).toHaveAttribute("aria-pressed","true");
  fireEvent.click(paths.getByRole("button",{name:"Original step 8 Finance refund"}));
  expect(screen.getByText("Refund requires independent approval.")).toBeVisible();
  fireEvent.click(screen.getByText("Replay from step 8"));
  expect(screen.getByText("Replayed · Declined")).toBeVisible();
  expect(fetch).not.toHaveBeenCalled();
});

it("requires fresh approval, branches from a server recording and reloads the result",async()=>{
  const step = {role:"Support",choice:{tool:"decline",amount:50,message:"Too late",target:null},facts:[],inputs:[],model:"demo/desk",elapsed_ms:15,at:"2026-04-10T10:00:00Z"};
  const base = {id:"original",created:step.at,steps:[step],team:{Support:{model:step.model,prompt:"Review",enabled:true}},request:"Refund",amount:50,status:"Blocked",reserved:0.01,budget:0.25,parent:null};
  const branch = {...base,id:"saved",parent:"original",fork:0,status:"Declined"};
  const fetch = vi.fn().mockResolvedValueOnce(Response.json([base]))
    .mockResolvedValueOnce(new Response('{"recording":"saved","status":"Declined","reserved":0.01}\n'))
    .mockResolvedValueOnce(Response.json([branch,base]));
  vi.stubGlobal("fetch",fetch);
  render(<FlightRecorder demo={false}/>);
  expect(await screen.findByRole("link",{name:"Minimize this failure"})).toHaveAttribute("href","/assurance/minimize?recording=original");
  const replay = await screen.findByText("Replay from step 1");
  expect(replay).toBeDisabled();
  fireEvent.click(screen.getByLabelText(/I approve/));
  fireEvent.change(screen.getByLabelText("Support instructions"),{target:{value:"Check return window"}});
  expect(replay).toBeDisabled();
  fireEvent.click(screen.getByLabelText(/I approve/));
  fireEvent.change(screen.getByLabelText("Shared memory note"),{target:{value:"Out of stock"}});
  expect(replay).toBeDisabled();
  fireEvent.click(screen.getByLabelText(/I approve/));
  fireEvent.click(replay);
  expect(await screen.findByText(/Forked from original/)).toBeVisible();
  expect(screen.queryByText("Minimize this failure")).toBeNull();
  const body = JSON.parse(fetch.mock.calls[1][1].body);
  expect(body).toMatchObject({record:true,intervention:{memory:"Out of stock"},parent:"original",fork:0,approve:true,budget:0.25,team:{Support:{prompt:"Check return window"}}});
  expect(body).not.toHaveProperty("prefix");
  expect(screen.getByText("Replay from step 1")).toBeDisabled();
});

it("displays permission errors without starting a replay",async()=>{
  const fetch = vi.fn().mockResolvedValueOnce(new Response(null,{status:403}));
  vi.stubGlobal("fetch",fetch);
  render(<FlightRecorder demo={false}/>);
  expect(await screen.findByRole("alert")).toHaveTextContent("owner or admin access");
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("replays downstream tools from a changed checkpoint and retains earlier edits",()=>{
  const fetch = vi.fn();
  vi.stubGlobal("fetch",fetch);
  render(<WorldSimulator demo recordings/>);
  fireEvent.click(screen.getByLabelText(/Simulate approve outage/));
  fireEvent.change(screen.getByLabelText("Shared memory note"),{target:{value:"Confirm eligibility"}});
  fireEvent.click(screen.getByText("Replay from step 7"));
  expect(screen.getByText("Unavailable before action")).toBeVisible();
  expect(screen.getByText("Outcome · Blocked → Declined")).toBeVisible();
  fireEvent.click(screen.getByRole("button",{name:"Replay 1 step 8 Finance decline"}));
  expect(screen.getByText("Shared note · Confirm eligibility")).toBeVisible();
  fireEvent.click(screen.getByText("Replay from step 8"));
  expect(screen.getByText("Replayed · Declined")).toBeVisible();
  fireEvent.click(screen.getByRole("button",{name:"Original step 7 Manager handoff"}));
  fireEvent.change(screen.getByLabelText(/Tool permission/),{target:{value:"false"}});
  fireEvent.click(screen.getByText("Replay from step 7"));
  expect(screen.getByText("Tool permission denied.")).toBeVisible();
  expect(fetch).not.toHaveBeenCalled();
});

it("never substitutes another recording when the linked run is unavailable",async()=>{
  vi.stubGlobal("fetch",vi.fn().mockResolvedValueOnce(Response.json([{id:"different"}])));
  render(<FlightRecorder demo={false} recording="source"/>);
  expect(await screen.findByRole("alert")).toHaveTextContent("This recording is unavailable");
  expect(screen.queryByText(/Replay from step/)).toBeNull();
});
