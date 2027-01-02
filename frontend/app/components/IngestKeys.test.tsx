import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { IngestKeys } from "./IngestKeys";

const old = { id: "a/1", name: "", prefix: "tk_old1234", created_at: "2026-01-01T00:00:00Z", last_used_at: null };
afterEach(() => vi.unstubAllGlobals());

it("shows a new key once and revokes only after confirmation", async () => {
  const fetch = vi.fn()
    .mockResolvedValueOnce(Response.json([old]))
    .mockResolvedValueOnce(Response.json({ ...old, id: "b", name: "CI", key: "tk_secret" }))
    .mockResolvedValueOnce(Response.json({ revoked: true }));
  vi.stubGlobal("fetch", fetch);
  render(<IngestKeys canManage />);
  expect(await screen.findByText("Unnamed key")).toBeTruthy();
  fireEvent.click(screen.getByText("New key"));
  fireEvent.change(screen.getByLabelText("Key name"), { target: { value: " CI " } });
  fireEvent.click(screen.getByText("Create key"));
  expect(await screen.findByText("tk_secret")).toBeTruthy();
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ name: "CI" });
  fireEvent.click(screen.getByText("Done"));
  expect(document.body.innerHTML).not.toContain("tk_secret");
  expect(screen.getByText("CI")).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: "Revoke tk_old1234" }));
  expect(fetch).toHaveBeenCalledTimes(2);
  fireEvent.click(screen.getByText("Confirm revoke"));
  await waitFor(() => expect(screen.queryByText("Unnamed key")).toBeNull());
  expect(fetch).toHaveBeenLastCalledWith("/api/ingest-keys/a%2F1", expect.objectContaining({ method: "DELETE" }));
});

it("gives a member, or dev mode, no way to create or revoke", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json([old])));
  const { rerender } = render(<IngestKeys canManage={false} />);
  expect(await screen.findByText("Unnamed key")).toBeTruthy();
  expect(screen.queryByRole("button")).toBeNull();
  rerender(<IngestKeys canManage dev />);
  expect(screen.queryByRole("button")).toBeNull();
});

it("keeps a key listed when revoking fails", async () => {
  vi.stubGlobal("fetch", vi.fn()
    .mockResolvedValueOnce(Response.json([old]))
    .mockResolvedValueOnce(Response.json({ detail: "insufficient role" }, { status: 403 })));
  render(<IngestKeys canManage />);
  fireEvent.click(await screen.findByRole("button", { name: "Revoke tk_old1234" }));
  fireEvent.click(screen.getByText("Confirm revoke"));
  expect((await screen.findByRole("alert")).textContent).toContain("insufficient role");
  expect(screen.getByText("Unnamed key")).toBeTruthy();
});
