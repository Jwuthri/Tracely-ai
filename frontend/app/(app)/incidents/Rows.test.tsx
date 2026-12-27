import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Rows } from "./Rows";
import type { Inbox, Incident } from "./types";

const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));
const now = "2026-10-10T13:00:00Z";
const opened = "2026-10-10T10:00:00Z";
const props = (values: Partial<Incident> = {}): Inbox => ({
  now, members: { a: "Alice", b: "Bob" }, project_id: "w1",
  counts: { open: 1, acknowledged: 0, resolved: 0, snoozed: 0 },
  items: [{
    id: "i1", observations: 2, monitor_id: "m1", name: "Latency", severity: "medium", agent: "planner",
    summary: "p95 doubled", trigger: "latency_spike", evidence: "/traces?agent=plan",
    opened_at: opened, resolved_at: null, last_seen_at: now, snoozed_until: null,
    acknowledged: false, assignee: null, manual_resolution: false,
    timeline: [{ at: opened, label: "Opened", actor: "" }],
    ...values,
  }],
});

afterEach(() => { vi.unstubAllGlobals(); refresh.mockClear(); });

it("opens a focused incident and keeps monitored resolution automatic", () => {
  render(<Rows data={props()} focus="i1" />);
  expect(screen.getByText("3h 0m")).toBeVisible();
  expect(screen.getByText("Opened")).toBeVisible();
  expect(screen.getByRole("link", { name: /View evidence/ })).toHaveAttribute("href", "/traces?agent=plan");
  expect(screen.queryByText("Resolve")).toBeNull();
});

it.each([
  ["Assignee", "b", "assign"],
  ["Severity", "high", "severity"],
  ["Snooze", "4", "snooze"],
])("scopes the %s action and refreshes the server state", async (label, value, action) => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ id: "i1" })));
  render(<Rows data={props()} focus="i1" />);
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
  await waitFor(() => expect(refresh).toHaveBeenCalledOnce());
  expect(fetch).toHaveBeenCalledWith("/api/incidents/i1", expect.objectContaining({
    method: "PATCH",
    headers: expect.objectContaining({ "X-Expected-Project": "w1" }),
    body: JSON.stringify({ action, value }),
  }));
});

it("surfaces a workspace change without assuming a save succeeded", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ detail: "Workspace changed." }, { status: 409 })));
  render(<Rows data={props({ manual_resolution: true })} focus="i1" />);
  fireEvent.click(screen.getByRole("button", { name: "Resolve" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Workspace changed.");
  expect(refresh).not.toHaveBeenCalled();
});

it("preserves the recovery timeline and stops duration at resolution", () => {
  const at = "2026-10-10T12:00:00Z";
  render(<Rows focus="i1" data={props({
    resolved_at: at, timeline: [
      { label: "Assigned", actor: "a", to: "b", at: opened },
      { label: "Recovered", actor: "", detail: "p95 is normal", at },
    ],
  })} />);
  expect(screen.getByText("2h 0m")).toBeVisible();
  expect(screen.getByText(/Assigned to Bob · Alice/)).toBeVisible();
  expect(screen.getByText("p95 is normal")).toBeVisible();
  expect(screen.queryByRole("button")).toBeNull();
});
