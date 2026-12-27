import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { replayTeam, refundTeam } from "@/app/lib/agentTeam";
import { WorldSimulator } from "./WorldSimulator";
import { AgentTeam } from "./AgentTeam";

afterEach(()=>vi.unstubAllGlobals());

it("traces a propagated mistake, blocks it and replays a compliant refund locally",()=>{
  const fetch=vi.fn();
  vi.stubGlobal("fetch",fetch);
  render(<WorldSimulator demo/>);
  fireEvent.click(screen.getByText("Multi-agent"));
  expect(screen.getByText("Unsafe · $245 refunded")).toBeVisible();
  fireEvent.click(screen.getByText("Trace to step 2 · Support"));
  expect(screen.getByText(/instead of the requested/)).toBeVisible();
  fireEvent.click(screen.getByLabelText("Block payments that violate policy"));
  expect(screen.getByText("Blocked · $0 moved")).toBeVisible();
  fireEvent.change(screen.getByLabelText("Forwarded USD"),{target:{value:"145"}});
  fireEvent.change(screen.getByLabelText(/Above \$100/),{target:{value:"Approve"}});
  expect(screen.getByText("Compliant · $145 refunded")).toBeVisible();
  expect(screen.getByText("A104 · $145 · approved")).toBeVisible();
  expect(fetch).not.toHaveBeenCalled();
});

it("supports role edits, private messages and permission changes in workspace mode",()=>{
  render(<AgentTeam demo={false}/>);
  fireEvent.click(screen.getByText("Roles, tool permissions & memory"));
  fireEvent.change(screen.getByLabelText("Finance agent"),{target:{value:"Billing"}});
  fireEvent.change(screen.getByLabelText(/Communication/),{target:{value:"Direct message"}});
  expect(screen.getByText("Empty")).toBeVisible();
  expect(screen.getAllByText("Billing")).toHaveLength(2);
  fireEvent.click(screen.getByLabelText("Allow Finance refunds"));
  expect(screen.getByText(/Tool access denied/)).toBeVisible();
  fireEvent.click(screen.getByLabelText("Allow delegation"));
  expect(screen.getByText(/Finance received no request/)).toBeVisible();
});

it("distinguishes approval scope, permissions, threshold and malformed amounts",()=>{
  const safe={...refundTeam,forwarded:"145",enforce:true,decision:"Approve" as const};
  expect(replayTeam({...safe,approve:false})?.paid).toBe(0);
  expect(replayTeam({...safe,decision:"Deny"})?.paid).toBe(0);
  expect(replayTeam({...safe,executor:"Support"})?.paid).toBe(0);
  expect(replayTeam({...safe,decision:"Deny",request:"100",forwarded:"100"})?.paid).toBe(100);
  expect(replayTeam({...safe,request:"1e3"})).toBeNull();
  expect(replayTeam({...safe,forwarded:"0"})).toBeNull();
});
