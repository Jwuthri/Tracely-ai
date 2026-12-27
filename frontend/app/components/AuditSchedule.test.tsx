import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { AuditDetail } from "@/app/lib/audits";
import { AuditSchedule } from "./AuditSchedule";

const audit = { id: "a", agent: "shipping", config: { limits: { budget_usd: 2 } } } as AuditDetail;
afterEach(() => vi.unstubAllGlobals());

it("keeps automatic spending opt-in and offers version monitoring only on an imported target", async () => {
  const response = { can_edit: true, enabled: false, reserved: 0 };
  const fetch = vi.fn().mockResolvedValue({ok: true, json: async () => response});
  vi.stubGlobal("fetch", fetch);
  render(<AuditSchedule audit={audit} />);
  fireEvent.click(screen.getByText("Continuous audits"));
  const enable = await screen.findByRole("button", {name:"Enable schedule"});
  fireEvent.click(enable);
  expect(fetch).toHaveBeenCalledTimes(1);
  fireEvent.change(screen.getByLabelText("Frequency"), {target:{value:"versions"}});
  fireEvent.click(screen.getByLabelText(/approve recurring/));
  fireEvent.click(enable);
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toMatchObject({
    watch_versions:true, cadence:"versions", run_cents:100, month_cents:500,
  });
});

it("shows members the last alert without spending controls", async () => {
  vi.stubGlobal("fetch", async () => ({ok: true, json: async () => ({
    can_edit:false, enabled:true, notice:"Review the run", last:"run",
  })}));
  render(<AuditSchedule audit={audit} />);
  fireEvent.click(screen.getByText("Continuous audits"));
  expect(await screen.findByText(/Latest automatic run/)).toHaveAttribute("href","/audits/a/runs/run");
  expect(screen.queryByText("Pause schedule")).toBeNull();
});
