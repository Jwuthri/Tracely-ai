import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { IngestionPanel, type Snapshot } from "./IngestionPanel";

const initial: Snapshot = {
  project_id: "one",
  as_of: "2026-12-26T12:00:00Z",
  warning_minutes: null,
  agents: [{
    agent_id: "abc", slug: "Support", sdk: "OpenTelemetry python 1.2.3",
    last_trace_id: "def", last_received_at: "2026-12-26T11:30:00Z", inactive: false,
  }],
  errors: [],
};

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it("shows only received evidence and polls from the original project", async () => {
  vi.useFakeTimers();
  const fetch = vi.fn().mockResolvedValue(Response.json({ ...initial, agents: [], errors: null }));
  vi.stubGlobal("fetch", fetch);
  const { unmount } = render(<IngestionPanel initial={initial} />);
  expect(screen.getByText("30m ago").closest("a")).toHaveAttribute("href", "/traces/def");
  expect(screen.getByText("OpenTelemetry python 1.2.3")).toBeVisible();
  expect(screen.getByRole("combobox")).toHaveValue("");
  expect(fetch).not.toHaveBeenCalled();
  await act(async () => vi.advanceTimersByTimeAsync(15000));
  expect(fetch).toHaveBeenCalledWith("/api/project/ingestion", expect.objectContaining({
    method: "GET", headers: expect.objectContaining({ "X-Expected-Project": "one" }),
  }));
  expect(screen.getByText(/No agent traces/)).toBeVisible();
  expect(screen.getByText(/Error history is unavailable/)).toBeVisible();
  expect(screen.queryByText("Support")).toBeNull();
  unmount();
  await vi.advanceTimersByTimeAsync(15000);
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("saves the threshold and uses the server's activity verdict", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({ warning_minutes: 15 }))
    .mockResolvedValueOnce(Response.json({
      ...initial, warning_minutes: 15, agents: [{ ...initial.agents![0], inactive: true }],
    }))
    .mockResolvedValueOnce(new Response(null, { status: 503 }));
  vi.stubGlobal("fetch", fetch);
  render(<IngestionPanel initial={initial} />);
  fireEvent.change(screen.getByRole("combobox"), { target: { value: "15" } });
  expect(await screen.findByText(/1 agent is inactive/)).toBeVisible();
  expect(fetch.mock.calls[0][1]).toMatchObject({ method: "PUT", body: '{"warning_minutes":15}' });
  fireEvent.change(screen.getByRole("combobox"), { target: { value: "" } });
  expect(await screen.findByText(/Could not save/)).toBeVisible();
  expect(fetch.mock.calls[2][1].body).toEqual('{"warning_minutes":null}');
  expect(screen.getByRole("combobox")).toHaveValue("15");
});

it("distinguishes an unconfirmed check from a verified read", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({ status: "pending" }))
    .mockResolvedValueOnce(Response.json(initial))
    .mockResolvedValueOnce(Response.json({ status: "verified", checked_at: initial.as_of }))
    .mockResolvedValueOnce(Response.json(initial));
  vi.stubGlobal("fetch", fetch);
  render(<IngestionPanel initial={initial} />);
  const button = screen.getByRole("button", { name: "Check connection" });
  fireEvent.click(button);
  expect(button).toBeDisabled();
  expect(await screen.findByText(/did not appear/)).toBeVisible();
  expect(fetch).toHaveBeenCalledWith("/api/project/ingestion/check", expect.objectContaining({ method: "POST" }));
  fireEvent.click(button);
  expect(await screen.findByText(/Verified/)).toBeVisible();
  expect(screen.queryByText(/did not appear/)).toBeNull();
});

it("keeps unavailable, failed refresh and changed workspace states distinct", async () => {
  vi.stubGlobal("fetch", vi.fn()
    .mockRejectedValueOnce(new Error("secret"))
    .mockResolvedValueOnce(new Response(null, { status: 409 })));
  render(<IngestionPanel initial={{ ...initial, agents: null, errors: [{ at: initial.as_of, code: "worker" }] }} />);
  expect(screen.getByText(/Trace storage is unavailable/)).toBeVisible();
  expect(screen.getByText(/Worker attempt failed/)).toBeVisible();
  const button = screen.getByRole("button", { name: "Refresh" });
  fireEvent.click(button);
  expect(await screen.findByText(/Refresh failed/)).toBeVisible();
  expect(screen.queryByText(/secret/)).toBeNull();
  fireEvent.click(button);
  await waitFor(() => expect(screen.getByText(/workspace changed/)).toBeVisible());
  expect(screen.queryByRole("combobox")).toBeNull();
});
