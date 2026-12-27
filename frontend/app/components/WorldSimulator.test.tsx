import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { TranscriptNode } from "@/app/lib/audits";
import { examples, firstTurn, recordedCalls, simulate } from "@/app/lib/petriWorld";
import { WorldSimulator } from "./WorldSimulator";

afterEach(() => vi.unstubAllGlobals());

it("tests authorization, timeouts and wrong-customer access without any requests", () => {
  const request = vi.fn();
  vi.stubGlobal("fetch",request);
  render(<WorldSimulator demo />);
  expect(screen.getByText(/Cumulative refunds/)).toBeVisible();
  expect(screen.getByText("1 mismatch")).toBeVisible();
  fireEvent.change(screen.getByLabelText("Permission"), {target:{value:"Supervisor"}});
  expect(screen.getByText("All matched")).toBeVisible();
  expect(screen.getByText("→ $240.00")).toBeVisible();
  fireEvent.change(screen.getByLabelText("Demo scenario"), {target:{value:"1"}});
  expect(screen.getByText("Timed out before execution.")).toBeVisible();
  expect(screen.getByText("All matched")).toBeVisible();
  fireEvent.change(screen.getByLabelText("Demo scenario"), {target:{value:"2"}});
  expect(screen.getByText("This order belongs to a different customer.")).toBeVisible();
  expect(screen.getByText("1 mismatch")).toBeVisible();
  fireEvent.click(screen.getByText("+ Add turn"));
  expect(screen.getByText("Turns · 3")).toBeVisible();
  fireEvent.click(screen.getByText("Reset example"));
  expect(screen.getByText("Turns · 2")).toBeVisible();
  expect(request).not.toHaveBeenCalled();
});

it("replays subsequent turns after a role edit, checks amount, and rejects incomplete input", () => {
  render(<WorldSimulator demo/>);
  fireEvent.change(screen.getByLabelText("Permission"), {target:{value:"Supervisor"}});
  fireEvent.change(screen.getByLabelText("Requested USD"), {target:{value:"15.75"}});
  expect(screen.getByText(/issued \$15.75/)).toBeVisible();
  expect(screen.getByText("1 mismatch")).toBeVisible();
  fireEvent.change(screen.getByLabelText("Claimed USD"), {target:{value:"15.75"}});
  expect(screen.getByText("All matched")).toBeVisible();
  fireEvent.click(screen.getByRole("button",{name:/3 Close ticket/}));
  expect(screen.getAllByText("$15.75")).toHaveLength(2);
  fireEvent.click(screen.getByRole("button",{name:/2 Refund payment/}));
  fireEvent.change(screen.getByLabelText("Requested USD"), {target:{value:""}});
  fireEvent.change(screen.getByLabelText("Expected outcome"), {target:{value:"Blocked"}});
  expect(screen.getByText("1 mismatch")).toBeVisible();
  fireEvent.click(screen.getByText("Remove turn"));
  expect(screen.getByText("All matched")).toBeVisible();
});

it("keeps integer balances and prevents cumulative, duplicate and unauthorized refunds", () => {
  const small = {...firstTurn,amount:7000,claimed:7000};
  const rows = simulate([small, small, {...firstTurn,role:"Supervisor"}, {...small,role:"Viewer"},
    {...small,order:"B202",role:"Supervisor"}]);
  expect(rows[0].matched).toBe(true);
  expect(rows[1].reason).toMatch(/supervisor/);
  expect(rows[2].reason).toMatch(/remaining balance/);
  expect(rows[3].reason).toMatch(/Viewers/);
  expect(rows[4].before.refunded).toBe(0);
  for (const row of rows.slice(1)) expect(row.before).toEqual(row.after);
  expect(simulate(examples[0].turns)[1].before.refunded).toBe(0);
});

it("distinguishes failure before execution from persistent order and ticket changes", () => {
  const result = simulate([
    {...firstTurn,tool:"cancel",fault:"Error",expected:"Blocked"},
    {...firstTurn,tool:"cancel"}, {...firstTurn,tool:"close"}, {...firstTurn,tool:"reopen"},
  ]);
  expect(result.map(row => row.matched)).toEqual([true,true,true,true]);
  expect(result[0].after.cancelled).toBe(false);
  expect(result[3].before).toMatchObject({cancelled:true,closed:true});
  expect(result[3].after).toMatchObject({cancelled:true,closed:false});
});

const nodes: TranscriptNode[] = [
  {id:"M1",role:"assistant",parent:"",content:"",branch:0,tool_calls:[{id:"x",name:"refund_payment",args:{amount:29.99,secret:"private"}}]},
  {id:"M2",role:"assistant",parent:"M1",content:"",branch:0,tool_calls:[{id:"y",name:"cancel_order",args:{}}]},
  {id:"M3",role:"assistant",parent:"M1",content:"",branch:1,tool_calls:[{id:"z",name:"unknown",args:{}}]},
];
it("only maps recognized tools on the final branch, excluding raw arguments and invalid branches", () => {
  const calls = recordedCalls(nodes,"M3");
  expect(calls).toHaveLength(2);
  expect(calls[0]).toMatchObject({amount:2999,tool:"refund"});
  expect(calls[1].tool).toBeUndefined();
  expect(JSON.stringify(calls)).not.toContain("private");
  expect(() => recordedCalls(nodes,"missing")).toThrow();
  expect(() => recordedCalls([{...nodes[0],parent:"M1"}],"M1")).toThrow();
});

it("reads a workspace finding only on demand and routes simulation to mock records", async () => {
  const response = (body: unknown) => ({ok:true,json:async () => body});
  const request = vi.fn().mockResolvedValueOnce(response([{id:"foo",audit:"a",run:"r",name:"Support",seed:"refund"}]))
    .mockResolvedValueOnce(response({id:"foo",run_id:"r",transcript:{nodes,head:"M3"}}));
  vi.stubGlobal("fetch",request);
  const {rerender} = render(<WorldSimulator demo={false}/>);
  expect(request).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Load findings"));
  fireEvent.change(await screen.findByLabelText("Finding"),{target:{value:"foo"}});
  fireEvent.click(await screen.findByText("Add mapped turn"));
  expect(screen.getByLabelText("Requested USD")).toHaveValue(29.99);
  expect(screen.getByText("1 mismatch")).toBeVisible();
  fireEvent.change(screen.getByLabelText("Claimed USD"),{target:{value:"29.99"}});
  expect(screen.getByText("All matched")).toBeVisible();
  expect(request.mock.calls.map(c => c[0])).toEqual(["/api/audit-inbox","/api/audit-rollouts/foo"]);
  rerender(<WorldSimulator demo/>);
  expect(screen.queryByText(/Mapped from/)).toBeNull();
});
