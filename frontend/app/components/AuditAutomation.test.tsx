import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Audit } from "@/app/lib/audits";
import { AuditAutomation, type ScheduleSummary } from "./AuditAutomation";

const audit = { id: "a", agent: "support", name: "Refunds", config: { limits: { budget_usd: 3 } } } as Audit;
const plan: ScheduleSummary = {
  audit_id: "a", enabled: true, next: null, reserved: 150,
  policy: { cadence: "versions", hour: 3, watch_versions: true, focus: true, month_cents: 400, run_cents: 50 },
};
afterEach(() => vi.unstubAllGlobals());

it("makes the sample schedule read-only and never loads a live editor", () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  render(<AuditAutomation demo audits={[audit]} schedules={[plan]} />);
  expect(screen.getByText(/Example schedules/)).toBeVisible();
  expect(screen.getByText("New versions only")).toBeVisible();
  expect(screen.getByText("$1.50 / $4.00 monthly")).toBeVisible();
  expect(screen.queryByRole("button")).toBeNull();
  expect(fetch).not.toHaveBeenCalled();
});

it("loads only the requested editor and refreshes its summary after pausing", async () => {
  const fetch = vi.fn().mockResolvedValueOnce({ok:true, json:async () => ({...plan, can_edit:true})})
    .mockResolvedValueOnce({ok:true, json:async () => ({...plan, can_edit:true, enabled:false})});
  vi.stubGlobal("fetch",fetch);
  render(<AuditAutomation demo={false} audits={[audit]} schedules={[plan]} />);
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button",{name:"Manage Refunds"}));
  fireEvent.click(await screen.findByRole("button",{name:"Pause schedule"}));
  expect(await screen.findByText("Paused")).toBeVisible();
  expect(fetch.mock.calls[1][1].method).toBe("DELETE");
});

it("distinguishes missing audits from a failed load", () => {
  const {rerender} = render(<AuditAutomation demo={false} audits={[]} schedules={[]} />);
  expect(screen.getByRole("link")).toHaveAttribute("href","/audits?tab=audits&new=1");
  rerender(<AuditAutomation demo={false} audits={[audit]} schedules={null}/>);
  expect(screen.getByRole("alert")).toHaveTextContent("Schedules couldn’t load");
});
