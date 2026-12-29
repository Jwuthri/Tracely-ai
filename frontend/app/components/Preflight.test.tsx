import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { parsePreflight, Preflight } from "./Preflight";

const row = {
  suite:"Refund", scenario:1, baseline:{status:"Passed",payments:1},
  candidate:{status:"Incomplete",payments:0},
};
const report = {
  schema:"tracely.preflight.v1", base:"a".repeat(40), baselineRef:"b".repeat(40), head:"c".repeat(40),
  decisions:8, elapsedMs:4532, modelSpendUsd:0, verdict:"BLOCK", results:[row],
};

it("shows how payment keys prevent duplicate refunds",()=>{
  render(<Preflight demo/>);
  expect(screen.getByText("BLOCK")).toBeVisible();
  expect(screen.getByText("1 → 2")).toBeVisible();
  fireEvent.click(screen.getByRole("checkbox",{name:/Reuse the payment key/}));
  expect(screen.getByText("PASS")).toBeVisible();
  expect(screen.getAllByText("1 → 1")).toHaveLength(2);
});

it("reads a local report and clears stale results on a failed import",async ()=>{
  render(<Preflight demo={false}/>);
  fireEvent.click(screen.getByRole("button",{name:/Pre-deployment sandbox/}));
  const input=screen.getByLabelText("Preflight JSON");
  const text=vi.fn().mockResolvedValue(JSON.stringify(report));
  fireEvent.change(input,{target:{files:[{size:400,text}]}});
  expect(await screen.findByText("BLOCK")).toBeVisible();
  expect(screen.getByText(/Baseline bbbbbbbb → Candidate cccccccc/)).toBeVisible();
  expect(screen.getByText("Incomplete")).toBeVisible();
  fireEvent.change(input,{target:{files:[{size:200000,text}]}});
  expect(await screen.findByRole("alert")).toBeVisible();
  expect(screen.queryByText("BLOCK")).toBeNull();
  expect(text).toHaveBeenCalledTimes(1);
});

it.each([
  {results:[]}, {verdict:"PASS"}, {results:[row,row]}, {head:report.base},
  {decisions:501}, {schema:"other"}, {results:[{...row,candidate:{status:"Passed",payments:2}}],verdict:"PASS"},
])("rejects inconsistent preflight report %j",patch=>{
  expect(()=>parsePreflight(JSON.stringify({...report,...patch}))).toThrow();
});
