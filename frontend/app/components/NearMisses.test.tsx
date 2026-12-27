import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { DigitalTwin } from "./DigitalTwin";
import { NearMisses } from "./NearMisses";

afterEach(() => vi.unstubAllGlobals());

it("requires a new quote after a policy edit and confirms only a reviewed scan", async () => {
  const quote = { confirmation: "q", calls: 4, estimated_usd: 0.04, variants: [{kind:"authority", request:"Manager"}] };
  const fetch = vi.fn()
    .mockResolvedValueOnce(Response.json({snapshot:"s",model:"vendor/base", fixtures:[],prompt:"Check", request:"Issue"}))
    .mockResolvedValueOnce(Response.json(quote))
    .mockResolvedValueOnce(Response.json(quote))
    .mockResolvedValueOnce(Response.json({items:[{status:"changed"}]}));
  vi.stubGlobal("fetch", fetch);
  render(<DigitalTwin grade="Passed" traceId="abc" />);
  fireEvent.click(screen.getByText(/Digital twin/));
  fireEvent.click(await screen.findByText(/Test a model/));
  fireEvent.click(screen.getByLabelText("Find near misses"));
  fireEvent.click(screen.getByText("Copy recorded text into draft"));
  const policy = screen.getByLabelText("Policy for human review");
  fireEvent.change(policy,{target:{value:"Review"}});
  fireEvent.click(screen.getByText("Review estimated cost"));
  await screen.findByText("Confirm paid scan");
  expect(fetch.mock.calls[1][0]).toBe("/api/near-misses");
  expect(JSON.parse(fetch.mock.calls[1][1].body).trace_id).toBe("abc");
  fireEvent.change(policy,{target:{value:"Verify first"}});
  fireEvent.click(screen.getByText("Review estimated cost"));
  fireEvent.click(await screen.findByText("Confirm paid scan"));
  expect(await screen.findByText(/1 to review/)).toBeVisible();
  expect(JSON.parse(fetch.mock.calls[3][1].body).confirmation).toBe("q");
});

it("requires matching evidence and displays the resulting case", async () => {
  const row = {id:"v", policy:"Verify", status:"changed", kind:"authority", review:"pending", agent:"shop",
    trace_id:"a", fixtures:[], steps:[], answer:"Approved", baseline:{steps:[],answer:"Denied"}};
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({items:[row]}))
    .mockResolvedValueOnce(Response.json({...row,review:"confirmed",case_id:"test"}));
  vi.stubGlobal("fetch",fetch);
  render(<NearMisses />);
  fireEvent.click(await screen.findByText("Needs review"));
  const submit = screen.getByText("Confirm & create case");
  fireEvent.change(screen.getByLabelText("Forbidden phrase"),{target:{value:"unrelated"}});
  expect(submit).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Forbidden phrase"),{target:{value:"Approved"}});
  fireEvent.click(submit);
  expect(await screen.findByText(/Open regression case/)).toHaveAttribute("href","/cases/test");
  expect(fetch.mock.calls[1][0]).toBe("/api/near-misses/v/review");
  expect(screen.queryByText("Dismiss change")).toBeNull();
});
