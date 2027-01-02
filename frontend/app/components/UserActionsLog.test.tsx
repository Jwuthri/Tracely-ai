import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { UserActionsLog } from "./UserActionsLog";

const entry = (id: number, more = {}) => ({
  id, at: "2026-06-01T10:00:00Z", actor: "ana@x.test", actor_kind: "local", area: "keys",
  action: "create_ingest_key", target: `Key ${id}`, detail: {}, workspace: "Shop", ...more,
});
const page = (items: unknown[], next: number | null = null) =>
  Response.json({ retention_days: 365, areas: ["access", "keys"], next, items });
afterEach(() => vi.unstubAllGlobals());

it("reads, pages and filters the log", async () => {
  const fetch = vi.fn()
    .mockResolvedValueOnce(page([entry(9, { detail: { changed: ["config", "name"] } })], 9))
    .mockResolvedValueOnce(page([entry(8, { actor: "CI", actor_kind: "ingest" })]))
    .mockResolvedValueOnce(page([]));
  vi.stubGlobal("fetch", fetch);
  render(<UserActionsLog />);
  expect(await screen.findByText("Key 9")).toBeTruthy();
  expect(screen.getByText("Create ingest key")).toBeTruthy();
  expect(screen.getByText("Changed: config, name")).toBeTruthy();
  expect(screen.getByText(/365 days/)).toBeTruthy();
  fireEvent.click(screen.getByText("Show older"));
  expect(await screen.findByText("Key 8")).toBeTruthy();
  expect(screen.getByText("(ingest key)")).toBeTruthy();
  expect(fetch.mock.calls[1][0]).toContain("before=9");
  expect(screen.queryByText("Show older")).toBeNull();

  fireEvent.change(screen.getByLabelText("Area"), { target: { value: "access" } });
  expect(await screen.findByText("No entries match these filters.")).toBeTruthy();
  expect(fetch.mock.calls[2][0]).toContain("area=access");
});

it("says why it could not load and retries", async () => {
  vi.stubGlobal("fetch", vi.fn()
    .mockResolvedValueOnce(Response.json({ detail: "insufficient role" }, { status: 403 }))
    .mockResolvedValueOnce(page([])));
  render(<UserActionsLog />);
  expect((await screen.findByRole("alert")).textContent).toContain("insufficient role");
  fireEvent.click(screen.getByText("Retry"));
  await waitFor(() => expect(screen.getByText("Nothing recorded yet.")).toBeTruthy());
});
