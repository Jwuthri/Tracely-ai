import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { RemediationLab } from "./RemediationLab";

afterEach(() => vi.unstubAllGlobals());

it("explores a refusal and a disputed result without billing", () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  render(<RemediationLab id="sample" demo />);
  fireEvent.click(screen.getByText(/Compare fixes/));
  expect(screen.getByText("Review · Fix B")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Fix A" }));
  expect(screen.getByText(/Decline every refund/)).toBeVisible();
  fireEvent.click(screen.getByLabelText("Simulate a disputed grade"));
  expect(screen.getByText("Inconclusive")).toBeVisible();
  expect(fetch).not.toHaveBeenCalled();
});

it("requires distinct approvals for model drafts and launching trials", async () => {
  const fetch = vi.fn()
    .mockResolvedValueOnce(Response.json({prompt:"Verify",objective:"Fraud",probe:"Pay",target:"Test",model:"Judge",count:2,scenarios:3,cap:4,fingerprint:"f",estimate:.005}))
    .mockResolvedValueOnce(Response.json({additions:["Ask","Check"],control:"Allow sale"}))
    .mockResolvedValueOnce(Response.json({detail:"Refresh the suite"},{status:409}));
  vi.stubGlobal("fetch", fetch);
  render(<RemediationLab id="a" demo={false} />);
  fireEvent.click(screen.getByText(/Compare fixes/));
  fireEvent.click(screen.getByText("Load original prompt"));
  fireEvent.click(await screen.findByText(/Approve AI draft/));
  expect(await screen.findByDisplayValue("Ask")).toBeVisible();
  const launch = screen.getByText("Approve and run comparison");
  expect(launch).toBeDisabled();
  fireEvent.click(screen.getByRole("checkbox"));
  expect(screen.getByText(/18 trials/)).toBeVisible();
  fireEvent.change(screen.getByRole("spinbutton"), {target:{value:"2"}});
  fireEvent.click(launch);
  expect(await screen.findByText("Refresh the suite")).toBeVisible();
  expect(fetch).toHaveBeenCalledTimes(3);
  expect(JSON.parse(fetch.mock.calls[2][1].body)).toEqual({
    additions:["Ask","Check"],control:"Allow sale",fingerprint:"f",budget_usd:2,approve:true,scenarios:true,
  });
});
