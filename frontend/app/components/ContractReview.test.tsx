import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { CustomWorld } from "./CustomWorld";

afterEach(() => vi.unstubAllGlobals());
const click = (name: string) => fireEvent.click(screen.getByRole("button", { name }));

it("turns a fictional breaking change into a denied test and previews a compatible update offline", () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  render(<CustomWorld demo />);
  fireEvent.click(screen.getByText("Tool contracts"));
  expect(screen.getByText(/refund-desk \(54\)/)).toBeVisible();
  click("Draft test for refund_payment");
  expect(screen.getByLabelText("Allow refund_payment")).not.toBeChecked();
  expect((screen.getByLabelText("Auditor instruction") as HTMLTextAreaElement).value).toContain(
    "payment_id CASE_42",
  );
  click("Try compatible version");
  expect(screen.getByText("No blocking changes detected")).toBeVisible();
  expect(fetch).not.toHaveBeenCalled();
});

it("compares captured versions without records and clears stale results", async () => {
  const fetch = vi.fn().mockResolvedValue({
    ok: true,
    json: async () => ({
      baseline: 2,
      candidate: 2,
      blocking: true,
      changes: [
        {
          tool: "cancel_booking",
          details: ["Permissions changed"],
          blocking: true,
          agents: [{ agent: "booking-agent", traces: 19 }],
        },
      ],
    }),
  });
  vi.stubGlobal("fetch", fetch);
  render(<CustomWorld demo={false} />);
  fireEvent.click(screen.getByText("Tool contracts"));
  click("Capture current baseline");
  fireEvent.click(screen.getByLabelText("Allow cancel_booking"));
  click("Capture current candidate");
  click("Compare contracts");
  expect(await screen.findByText("booking-agent (19)")).toBeVisible();
  const payload = JSON.parse(fetch.mock.calls.find(([url]) => url === "/api/tool-contracts")![1].body);
  expect(payload.telemetry).toBe(true);
  expect(JSON.parse(payload.candidate)).not.toHaveProperty("records");
  expect(JSON.parse(payload.candidate).rules.cancel_booking.allow).not.toEqual(
    JSON.parse(payload.baseline).rules.cancel_booking.allow,
  );
  fireEvent.change(screen.getByLabelText("Candidate JSON"), {
    target: { value: "{}" },
  });
  expect(screen.queryByText("Review required")).toBeNull();
});
