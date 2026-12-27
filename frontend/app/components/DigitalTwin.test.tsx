import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { DigitalTwin } from "./DigitalTwin";

afterEach(() => vi.unstubAllGlobals());

const capture = {
  snapshot: "abc",
  model: "vendor/base", version: "v1", prompt: "Recorded policy", request: "Original request",
  answer: "Historical", fixtures: [
    {step:1,name:"verify",alias:"verify",input:{},output:{approved:true}},
    {step:2,name:"refund",alias:"refund",input:{},output:"[text]"},
  ],
};

async function open() {
  const fetch = vi.fn()
    .mockResolvedValueOnce(Response.json(capture))
    .mockResolvedValueOnce(Response.json({ confirmation: "a", estimated_usd: .04, calls: 3 }))
    .mockResolvedValueOnce(Response.json({ steps: [1], answer: "New answer", status: "answered" }));
  vi.stubGlobal("fetch",fetch);
  render(<DigitalTwin traceId="t1" grade="Failed" />);
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText(/Digital twin/));
  await screen.findByText(/2 of 2 calls/);
  return fetch;
}

it("replays permissions offline, halting at the first blocked step", async () => {
  const fetch = await open();
  fireEvent.click(screen.getByRole("checkbox",{name:/verify/}));
  expect(screen.getByText("0 of 2 calls reachable")).toBeVisible();
  expect(screen.getByText("Unreachable")).toBeVisible();
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("does not copy a trace into a model request unless asked or run before review", async () => {
  const fetch = await open();
  fireEvent.click(screen.getByText("Test a model or prompt"));
  expect(screen.getByRole("button",{name:"Review estimated cost"})).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Test system prompt"),{target:{value:"Verify."}});
  fireEvent.change(screen.getByLabelText("Test user request"),{target:{value:"Example."}});
  fireEvent.click(screen.getByRole("button",{name:"Review estimated cost"}));
  const submit = await screen.findByText("Confirm paid simulation");
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({
    snapshot:"abc",model:"vendor/base",prompt:"Verify.",request:"Example.",allowed:[1,2],
  });
  fireEvent.click(submit);
  await waitFor(() => expect(screen.getByText("New answer")).toBeVisible());
  expect(screen.getByText("Historical")).toBeVisible();
  expect(screen.getByText("Simulated · ungraded")).toBeVisible();
  expect(JSON.parse(fetch.mock.calls[2][1].body).confirmation).toBe("a");
  fireEvent.click(screen.getByRole("checkbox",{name:/refund/}));
  expect(screen.queryByText("New answer")).toBeNull();
});
